# Instalador Solutech

Instala o **Agente Solutech** neste Home Assistant, para a casa aparecer no portal da Solutech.

## Como usar

1. No portal Solutech, abra o cliente e clique em **Gerar código de instalação**. Anote o código (vale 24 horas e uma vez só).
2. Aqui, na aba **Configuração**, cole o código em **Código de instalação** e clique em **Salvar**. Não mude o endereço do Orion.
3. Na aba **Informações**, clique em **Iniciar**.
4. Na aba **Registro**, acompanhe. No fim aparece "Pronto. Reiniciando o Home Assistant" e o HA reinicia sozinho (1 a 2 minutos).
5. Depois do reinício: **Configurações › Dispositivos e serviços**. O **Solutech Agente** aparece em "Descobertos": clique em **Adicionar** e confirme. Se não aparecer, clique em **Adicionar integração**, procure **Solutech Agente** e confirme (o código já está guardado: não precisa digitar).
6. No portal, o cliente passa a aparecer como **conectado**.

O complemento roda uma vez e para sozinho. Depois do Agente instalado, pode desinstalar o complemento.

## Se der erro

O registro mostra uma linha começando com **ERRO**:

- **Código inválido, vencido ou já usado:** gere outro no portal, cole na Configuração e inicie de novo.
- **Não consegui falar com o Orion:** o HA está sem internet. Confira a rede e inicie de novo.
- **A assinatura do pacote não é da Solutech:** não instala nada. Avise a Solutech.

## O que ele faz

Baixa o Agente do portal da Solutech por um link de uso único, confere que o pacote foi assinado pela Solutech e copia para `custom_components/solutech_agent`. Não mexe em nenhuma outra integração, nem no `configuration.yaml`. O código fica guardado em `solutech/instalador.json` até o Agente se cadastrar, e então é apagado.
