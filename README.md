# Complementos da Solutech Automação para o Home Assistant

| Complemento | Para quê |
| --- | --- |
| [Instalador Solutech](solutech_instalador/) | Instala o Agente Solutech com o código de instalação do portal. |

Para adicionar este repositório no HA: **Configurações › Complementos › Loja de complementos › ⋮ › Repositórios** e cole:

```
https://github.com/aerciompr/solutech-addons
```

Precisa de um HA OS ou Supervised em 64 bits (amd64 ou aarch64).

Para HA sem complementos (HA Container), a Solutech envia o passo a passo da instalação manual.

O código do Agente Solutech não está neste repositório: o Instalador baixa do portal da Solutech, com o código de instalação do cliente, e confere a assinatura antes de copiar.
