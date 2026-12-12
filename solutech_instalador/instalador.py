#!/usr/bin/env python3
"""Instalador Solutech: instala o Agente Solutech num Home Assistant OS/Supervised.

Roda uma vez (complemento com startup: once) e para:
1. lê o código de instalação das opções do complemento;
2. pede ao Orion o pacote do Agente (POST /api/agent/instalador, docs/protocolos/instalador.md);
3. baixa pelo link de uso único, confere tamanho, sha256 e a assinatura Ed25519;
4. copia para /config/custom_components/solutech_agent (trocando a pasta inteira);
5. guarda o código em /config/solutech/instalador.json para o Agente usar no primeiro início;
6. pede o reinício do HA ao Supervisor.

Só biblioteca padrão. O código de instalação nunca aparece no log. O código do Agente não
vem neste repositório: chega do Orion, assinado com a chave da Solutech.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import stat
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

VERSAO_INSTALADOR = "0.2.2"
PRODUTO = "solutech-agent"
# Chave pública das versões Solutech (a mesma do custom_components/solutech_agent/assinatura.py).
CHAVE_PUBLICA = "ShJQ/2euTJ704LqhgHAY6W4ID8PcMa6JP8zv+Au0sy4="
HOSTS_TESTE = {"127.0.0.1", "localhost", "host.docker.internal"}  # só para testes: http permitido (os mesmos do Agente)
MAX_PACOTE = 5 * 1024 * 1024
MAX_ARQUIVO = 2 * 1024 * 1024
PASTA_AGENTE = "custom_components/solutech_agent"
ARQUIVO_CODIGO = "solutech/instalador.json"


class Falha(Exception):
    """Erro para a pessoa ler no log do complemento (nunca com o código)."""


# -- Ed25519 (RFC 8032, seção 5.1.7: só a verificação) ------------------------------
# Escrito a partir da RFC; a biblioteca padrão do Python não tem Ed25519.

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_RAIZ_MENOS_UM = pow(2, (_P - 1) // 4, _P)


def _soma(a: tuple, b: tuple) -> tuple:
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    pa = (y1 - x1) * (y2 - x2) % _P
    pb = (y1 + x1) * (y2 + x2) % _P
    pc = t1 * 2 * _D * t2 % _P
    pd = z1 * 2 * z2 % _P
    e, f, g, h = pb - pa, pd - pc, pd + pc, pb + pa
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _vezes(n: int, ponto: tuple) -> tuple:
    acc = (0, 1, 1, 0)
    while n > 0:
        if n & 1:
            acc = _soma(acc, ponto)
        ponto = _soma(ponto, ponto)
        n >>= 1
    return acc


def _iguais(a: tuple, b: tuple) -> bool:
    return (a[0] * b[2] - b[0] * a[2]) % _P == 0 and (a[1] * b[2] - b[1] * a[2]) % _P == 0


def _x_de(y: int, sinal: int) -> int | None:
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sinal else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _RAIZ_MENOS_UM % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if (x & 1) != sinal else x


def _ponto(dados: bytes) -> tuple | None:
    if len(dados) != 32:
        return None
    y = int.from_bytes(dados, "little")
    sinal, y = y >> 255, y & ((1 << 255) - 1)
    x = _x_de(y, sinal)
    return None if x is None else (x, y, 1, x * y % _P)


_GY = 4 * pow(5, _P - 2, _P) % _P
_G = (_x_de(_GY, 0), _GY, 1, _x_de(_GY, 0) * _GY % _P)


def ed25519_valida(chave_publica: bytes, mensagem: bytes, assinatura: bytes) -> bool:
    if len(chave_publica) != 32 or len(assinatura) != 64:
        return False
    a, r = _ponto(chave_publica), _ponto(assinatura[:32])
    if a is None or r is None:
        return False
    s = int.from_bytes(assinatura[32:], "little")
    if s >= _L:
        return False
    h = int.from_bytes(hashlib.sha512(assinatura[:32] + chave_publica + mensagem).digest(), "little") % _L
    return _iguais(_vezes(s, _G), _soma(r, _vezes(h, a)))


def texto_assinado(versao: str, sha256: str, tamanho: int) -> bytes:
    """O mesmo JSON canônico do Agente (protocol.texto_assinado), com produto solutech-agent."""
    return json.dumps({"produto": PRODUTO, "sha256": sha256, "tamanho": tamanho, "versao": versao},
                      sort_keys=True, separators=(",", ":")).encode()


# -- passos ------------------------------------------------------------------------


def ler_opcoes(arquivo: Path) -> tuple[str, str]:
    try:
        opcoes = json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise Falha("Não consegui ler as opções do complemento.") from err
    codigo = "".join(str(opcoes.get("codigo_instalacao", "")).split()).upper()
    url = str(opcoes.get("url_orion", "")).strip().rstrip("/")
    if not codigo:
        raise Falha("Preencha o código de instalação na aba Configuração do complemento (o código vem do portal, no cliente).")
    if not 6 <= len(codigo) <= 40 or not all(c.isalnum() or c == "-" for c in codigo):
        raise Falha("O código de instalação está num formato inválido: confira no portal.")
    partes = urlsplit(url)
    if partes.username or partes.password or partes.query or not partes.hostname or partes.path not in ("", "/"):
        raise Falha("Endereço do Orion inválido: use só https://endereco (sem caminho).")
    if partes.scheme != "https" and not (partes.scheme == "http" and partes.hostname in HOSTS_TESTE):
        raise Falha("O endereço do Orion precisa começar com https://.")
    return codigo, url


def _abrir(pedido: urllib.request.Request, limite: int) -> bytes:
    class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return None

    abridor = urllib.request.build_opener(_SemRedirecionar)
    with abridor.open(pedido, timeout=60) as resposta:
        dados = resposta.read(limite + 1)
    if len(dados) > limite:
        raise Falha("O Orion mandou mais dados do que o esperado.")
    return dados


def pedir_pacote(url_orion: str, codigo: str) -> dict:
    corpo = json.dumps({"codigo_instalacao": codigo, "instalador": VERSAO_INSTALADOR}).encode()
    pedido = urllib.request.Request(f"{url_orion}/api/agent/instalador", data=corpo, method="POST",
                                    headers={"Content-Type": "application/json", "User-Agent": f"solutech-instalador/{VERSAO_INSTALADOR}"})
    try:
        resposta = json.loads(_abrir(pedido, 64 * 1024))
    except urllib.error.HTTPError as err:
        if err.code in (401, 403, 404):
            raise Falha("Código inválido, vencido ou já usado. Gere outro no portal e cole na Configuração.") from None
        if err.code == 429:
            raise Falha("Tentativas demais deste endereço. Espere 15 minutos e tente de novo.") from None
        raise Falha(f"O Orion respondeu erro {err.code}. Tente de novo em alguns minutos.") from None
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise Falha(f"Não consegui falar com o Orion em {url_orion}: confira a internet do HA.") from err
    try:
        info = {"versao": str(resposta["versao"]), "assinatura": str(resposta["assinatura"]),
                "url": str(resposta["pacote"]["url"]), "sha256": str(resposta["pacote"]["sha256"]).lower(),
                "tamanho": int(resposta["pacote"]["tamanho"])}
    except (KeyError, TypeError, ValueError) as err:
        raise Falha("Resposta do Orion incompleta.") from err
    alvo, orion = urlsplit(info["url"]), urlsplit(url_orion)
    if (alvo.scheme, alvo.hostname, alvo.port) != (orion.scheme, orion.hostname, orion.port) or alvo.username:
        raise Falha("O Orion indicou um download fora do próprio Orion: recusado.")
    if not 0 < info["tamanho"] <= MAX_PACOTE:
        raise Falha("Pacote do Agente com tamanho inválido.")
    return info


def baixar(info: dict, codigo: str) -> bytes:
    pedido = urllib.request.Request(info["url"], headers={"Authorization": f"Codigo {codigo}",
                                                          "User-Agent": f"solutech-instalador/{VERSAO_INSTALADOR}"})
    try:
        return _abrir(pedido, info["tamanho"])
    except urllib.error.HTTPError as err:
        raise Falha(f"O download do Agente falhou (erro {err.code}). Rode o complemento de novo.") from None
    except (urllib.error.URLError, OSError) as err:
        raise Falha("O download do Agente caiu no meio. Rode o complemento de novo.") from err


def conferir(dados: bytes, info: dict, chave_publica: str = CHAVE_PUBLICA) -> None:
    if len(dados) != info["tamanho"] or hashlib.sha256(dados).hexdigest() != info["sha256"]:
        raise Falha("O pacote baixado não confere (tamanho ou sha256): nada foi instalado.")
    try:
        assinatura = base64.b64decode(info["assinatura"], validate=True)
    except ValueError:
        assinatura = b""
    if not ed25519_valida(base64.b64decode(chave_publica), texto_assinado(info["versao"], info["sha256"], info["tamanho"]), assinatura):
        raise Falha("A assinatura do pacote não é da Solutech: nada foi instalado.")


def ler_zip(dados: bytes, versao: str) -> dict[str, bytes]:
    """Só custom_components/solutech_agent/ (e o arquivo de versão), sem caminho estranho nem link."""
    arquivos: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(dados)) as zf:
            for item in zf.infolist():
                nome = item.filename
                if item.is_dir():
                    continue
                caminho = PurePosixPath(nome)
                if caminho.is_absolute() or ".." in caminho.parts or "\\" in nome or stat.S_ISLNK(item.external_attr >> 16):
                    raise Falha("Pacote com caminho inválido: nada foi instalado.")
                if nome != "solutech-pacote/VERSAO-solutech_agent" and not nome.startswith(PASTA_AGENTE + "/"):
                    raise Falha("Pacote com arquivo fora do Agente: nada foi instalado.")
                if item.file_size > MAX_ARQUIVO:
                    raise Falha("Pacote com arquivo grande demais: nada foi instalado.")
                arquivos[nome] = zf.read(item)
    except zipfile.BadZipFile as err:
        raise Falha("O pacote não é um zip válido: nada foi instalado.") from err
    try:
        manifesto = json.loads(arquivos[f"{PASTA_AGENTE}/manifest.json"])
    except (KeyError, ValueError) as err:
        raise Falha("Pacote sem o manifest.json do Agente: nada foi instalado.") from err
    if manifesto.get("domain") != "solutech_agent" or manifesto.get("version") != versao:
        raise Falha("O pacote não é a versão do Agente anunciada pelo Orion: nada foi instalado.")
    return arquivos


def instalar(raiz: Path, arquivos: dict[str, bytes]) -> None:
    """Escreve numa pasta ao lado e troca a pasta do Agente inteira."""
    destino = raiz / PASTA_AGENTE
    novo, velho = destino.with_name(".solutech_agent.novo"), destino.with_name(".solutech_agent.anterior")
    for pasta in (novo, velho):
        shutil.rmtree(pasta, ignore_errors=True)
    for nome, conteudo in arquivos.items():
        if not nome.startswith(PASTA_AGENTE + "/"):
            continue
        alvo = novo / nome[len(PASTA_AGENTE) + 1:]
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_bytes(conteudo)
    if destino.exists():
        destino.replace(velho)
    novo.replace(destino)
    shutil.rmtree(velho, ignore_errors=True)
    if "solutech-pacote/VERSAO-solutech_agent" in arquivos:
        (raiz / "solutech-pacote").mkdir(exist_ok=True)
        (raiz / "solutech-pacote" / "VERSAO-solutech_agent").write_bytes(arquivos["solutech-pacote/VERSAO-solutech_agent"])


def guardar_codigo(raiz: Path, url_orion: str, codigo: str) -> None:
    """Para o Agente cadastrar sozinho no primeiro início (o arquivo é apagado depois do cadastro)."""
    partes = urlsplit(url_orion)
    ws = ("wss" if partes.scheme == "https" else "ws") + "://" + partes.netloc + "/ws/agent"
    arquivo = raiz / ARQUIVO_CODIGO
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    tmp = arquivo.with_name(".instalador.json.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"url": ws, "codigo": codigo}, f)
    tmp.replace(arquivo)


def anunciar() -> None:
    """Pede ao Supervisor para o HA mostrar o Agente em "Descobertos" (se falhar, a pessoa adiciona pela tela)."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    pedido = urllib.request.Request("http://supervisor/discovery", method="POST",
                                    data=json.dumps({"service": "solutech_agent", "config": {}}).encode(),
                                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(pedido, timeout=30).close()
    except (urllib.error.URLError, OSError):
        print("Aviso: não consegui anunciar o Agente; depois do reinício, adicione pela tela (Adicionar integração).", flush=True)


def reiniciar_ha() -> None:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise Falha("O Agente foi copiado, mas não tenho acesso ao Supervisor para reiniciar: reinicie o HA pela tela "
                    "(Configurações › Sistema › Reiniciar) e depois adicione o Solutech Agente.")
    pedido = urllib.request.Request("http://supervisor/core/restart", data=b"", method="POST",
                                    headers={"Authorization": f"Bearer {token}"})
    try:
        urllib.request.urlopen(pedido, timeout=30).close()
    except (urllib.error.URLError, OSError) as err:
        raise Falha("O Agente foi copiado, mas não consegui pedir o reinício: reinicie o HA pela tela "
                    "(Configurações › Sistema › Reiniciar) e depois adicione o Solutech Agente.") from err


def rodar(opcoes: Path, raiz: Path, reiniciar=reiniciar_ha, chave_publica: str = CHAVE_PUBLICA, anunciar_agente=anunciar) -> str:
    codigo, url_orion = ler_opcoes(opcoes)
    print(f"Instalador Solutech {VERSAO_INSTALADOR}: pedindo o Agente ao Orion ({url_orion})...", flush=True)
    info = pedir_pacote(url_orion, codigo)
    print(f"Baixando o Agente {info['versao']} ({info['tamanho'] // 1024} KB)...", flush=True)
    dados = baixar(info, codigo)
    conferir(dados, info, chave_publica)
    arquivos = ler_zip(dados, info["versao"])
    print("Assinatura conferida. Copiando para /config/custom_components/solutech_agent ...", flush=True)
    instalar(raiz, arquivos)
    guardar_codigo(raiz, url_orion, codigo)
    anunciar_agente()
    print("Agente copiado. Pedindo o reinício do Home Assistant...", flush=True)
    reiniciar()
    print("Pronto. O Home Assistant está reiniciando: depois, em Configurações › Dispositivos e serviços, "
          "o Solutech Agente aparece para confirmar.", flush=True)
    return info["versao"]


def main() -> int:
    try:
        rodar(Path("/data/options.json"), Path("/homeassistant"))
    except Falha as err:
        print(f"ERRO: {err}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
