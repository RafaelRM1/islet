# Islet no Windows 11

Uma ilha no topo da tela que acompanha o Claude Code, o Codex e o OpenCode. Ela mostra o que cada
sessão está fazendo e deixa você permitir ou negar os pedidos dos agentes sem voltar ao terminal.

Este guia trata só do Windows. Os estados das sessões, o iPhone e a privacidade estão no
[README principal](README.md), em inglês.

## Instalar em qualquer computador

### O que o computador precisa ter

- Windows 11 de 64 bits. Em processadores ARM o instalador abre, mas ninguém testou ainda.
- Pelo menos um dos agentes, instalado direto no Windows. Agentes dentro do WSL não aparecem na ilha.

Não precisa de Python, de Git nem de senha de administrador.

### 1. Leve o instalador até lá

O arquivo é um só: `IsletSetup.exe`, com cerca de 13 MB. Baixe na
[página de versões](https://github.com/RafaelRM1/islet/releases) ou [gere o seu](#gerar-o-instalador). Também
pode ir por pendrive, rede ou nuvem.

Para ter certeza de que o arquivo chegou inteiro e é o mesmo, rode isto nos dois computadores, na
pasta do arquivo, e compare os códigos:

```powershell
Get-FileHash .\IsletSetup.exe
```

### 2. Abra o instalador

1. Dê dois cliques em `IsletSetup.exe`. Se aparecer um aviso do Windows, veja
   [a próxima seção](#se-o-windows-avisar-ou-bloquear).
2. Marque os agentes que quer conectar. Os que já foram usados no computador vêm marcados.
3. Escolha se o Islet deve abrir junto com o Windows.
4. Conclua e deixe marcada a opção de iniciar o Islet. A ilha aparece no topo da tela.

A instalação vale só para o usuário que a fez. Se outra pessoa usa o mesmo computador com outra
conta, ela precisa instalar na conta dela.

### 3. Termine de conectar os agentes

- **Claude Code e OpenCode:** feche e abra de novo as sessões que já estavam abertas.
- **Codex:** abra o Codex, digite `/hooks` e confie nas entradas do Islet. Sem isso ele não as executa.

### 4. Confira

Abra um terminal **novo** e rode:

```powershell
islet doctor
```

Deve aparecer `Islet running      yes` e `connected` ao lado dos agentes escolhidos. Se você só usa o
Claude Code pelo app do Claude, é normal ler `not installed; hooks connected`: o que importa é o
`hooks connected`.

Para ver a ilha com sessões de exemplo:

```powershell
islet demo
```

## Se o Windows avisar ou bloquear

O Islet não tem assinatura digital, que é paga. Por isso o Windows não sabe quem o fez. Há dois casos:

**"O Windows protegeu o computador" (SmartScreen).** É um aviso. Se você confia em quem passou o
arquivo e o código do passo 1 bateu, clique em **Mais informações** e em **Executar assim mesmo**.

**Controle Inteligente de Aplicativos.** Este bloqueia de vez, sem botão para continuar, e pode barrar
o instalador ou só uma parte do Islet. Para saber se ele está ligado, abra **Segurança do Windows**,
**Controle de aplicativos e do navegador**. Ele não aceita exceção para um programa só, e desligá-lo
reduz a proteção do computador inteiro. Não recomendamos desligar por causa do Islet. A solução
certa é assinar o programa.

Em computador de empresa ou escola, a administração também pode impedir programas sem assinatura.
Nesse caso, fale com o suporte.

## Usar

| Comando | O que faz |
| --- | --- |
| `islet` | Abre a ilha e ocupa o terminal. Pelo menu Iniciar ela abre sem terminal |
| `islet quit` | Fecha a ilha |
| `islet demo` | Envia sessões de exemplo |
| `islet doctor` | Mostra o que está instalado e conectado |
| `islet install --only codex` | Conecta um agente depois (`claude`, `codex` ou `opencode`) e liga o início com o Windows. Para não ligar, acrescente `--no-autostart` |
| `islet wireguard` | Cria um túnel para usar o iPhone fora de casa |

Se o Islet estiver fechado, os agentes funcionam como se ele não existisse.

## Responder ao Claude Code

Quando o Claude termina, clique na sessão na ilha, escreva e aperte Enter. Ele continua dali. Clique na
mensagem dele para abrir o app do Claude ou o terminal em que ele está.

- As perguntas de múltipla escolha do Claude aparecem na ilha, com as opções e um campo para resposta própria.
- Seu texto chega ao Claude como um aviso do Islet. Por isso ele não aparece na conversa como uma mensagem
  digitada por você.
- No app do Claude, a ilha abre o app, mas não escolhe a sessão.
- Planos ainda são aprovados no próprio Claude. O Codex e o OpenCode não aceitam texto pela ilha.

## Mensagens do WhatsApp e do Discord

A ilha pode mostrar as mensagens novas dos aplicativos WhatsApp e Discord instalados no computador, e os avisos
do aplicativo do Gemini.
Vem desligado. Para ligar, abra a ilha, clique em **Messages** e em **Turn on messages**.

- A mensagem aparece na ilha por 15 segundos, com o nome e o começo do texto. Com o mouse em cima, ela espera.
- O **X** pequeno à direita fecha a notificação, na ilha e na central do Windows. O aplicativo não a marca como lida.
- O primeiro clique mostra a mensagem com um campo de resposta. Ela fica aberta até você responder, fechar no X ou
  clicar na mensagem, o que abre o aplicativo.
- **WhatsApp:** Enter envia a resposta, e o clique abre a conversa.
- **Discord:** a notificação dele não aceita resposta. A ilha copia o que você escreveu e abre o Discord.
  Vá até a conversa e cole com Ctrl+V.
- A ilha guarda as 20 mensagens mais recentes. Clique na ilha para ver a lista. Cada uma fica lá até você fechar no
  X, abrir o aplicativo ou responder, mesmo que já tenha lido no celular. Elas somem ao fechar o Islet.
- Nada aparece em tela cheia, em apresentação ou no Não perturbe. Conversas silenciadas também não.
- Cada notificação aceita uma resposta. Para escrever mais, abra o aplicativo. Não dá para atender chamadas.
- O Islet lê só as notificações desses aplicativos, não grava nada e não as envia ao iPhone. Quem
  olhar sua tela consegue ler as mensagens.

**Para ver as mensagens só na ilha**, abra **Configurações**, **Sistema**, **Notificações**, clique no aplicativo e
desmarque só as faixas de notificação. Deixe ligadas as notificações e a central de notificações: é dali que a
ilha lê. Em tela cheia, então, nenhum aviso aparece; a mensagem fica na lista da ilha.

Se nada aparecer, confira em **Configurações** do Windows se as notificações do aplicativo estão
ligadas e, em **Privacidade e segurança**, **Notificações**, se os aplicativos podem acessá-las.

## Ícones de atalho

Com a ilha aberta, há uma fileira de ícones acima do que está tocando. A seta volta ao aplicativo que você
usava antes. Ela começa com o Claude, o WhatsApp e o Discord, se estiverem instalados.

- O **+** no fim da fileira abre a lista dos aplicativos do menu Iniciar. Busque pelo nome, clique em **Add** para
  pôr um ícone e em **Remove** para tirar. Cabem até 8.
- O do Gemini abre uma conversa na própria ilha. O do Claude leva ao terminal se a sessão mais recente estiver em um.
  Os outros só abrem o aplicativo.

## Player

Clique no título do que está tocando para ir até lá. Num navegador, a ilha procura a aba pelo título e a traz para a
frente, mesmo que esteja atrás de outras. Em outros aplicativos, ela traz a janela do aplicativo.

## Conversar com o Gemini na ilha

1. Clique no ícone do Gemini e em **Create a key in the browser**. Entre na sua conta do Google e crie uma
   chave no Google AI Studio. É grátis, e é preciso ter 18 anos ou mais.
2. Copie a chave, cole na ilha e clique em **Save key**. Não mostre essa chave a ninguém.
3. Escreva e aperte Enter. Se você fechar a ilha, a resposta aparece nela quando chegar.

- A conversa é separada das do aplicativo do Gemini e some ao clicar em **New chat** ou fechar o Islet.
- **No plano grátis do Google, o que você escreve pode ser usado para melhorar os produtos dele e lido por
  pessoas.** Não envie nada privado. O plano grátis também tem limite de uso.
- A chave fica criptografada neste computador. **Remove my key** apaga a cópia da ilha. Para cancelar a chave de
  vez, exclua-a no Google AI Studio.

## Mudar a altura da ilha

Ela fica 34 pixels abaixo do topo, para não cobrir as abas do navegador. Para mudar, abra
`%LOCALAPPDATA%\Islet\config\config.json`, altere o número em `"top"` e abra o Islet de novo. Zero encosta
no topo.

## Atualizar

Rode o `IsletSetup.exe` novo por cima. Ele fecha a ilha sozinho e mantém suas configurações. Depois,
abra o Islet de novo.

## Desinstalar

Abra **Configurações**, **Aplicativos**, **Aplicativos instalados**, procure **Islet** e desinstale.
Isso desconecta os agentes e apaga as configurações do Islet e os celulares pareados. As outras
configurações dos agentes ficam como estavam.

## O que muda no computador

| O quê | Onde |
| --- | --- |
| Programa | `%LOCALAPPDATA%\Programs\Islet` |
| Configurações e registro de decisões | `%LOCALAPPDATA%\Islet` |
| Atalho | Menu Iniciar |
| Comando `islet` | `PATH` do seu usuário |
| Início com o Windows, se escolhido | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` |
| Hooks do Claude Code, se escolhido | `%USERPROFILE%\.claude\settings.json` |
| Hooks do Codex, se escolhido | `%USERPROFILE%\.codex\hooks.json` |
| Plugin do OpenCode, se escolhido | `%USERPROFILE%\.config\opencode\plugins\islet.js` |

Se `settings.json` ou `hooks.json` já existiam, o original fica guardado ao lado, com o final
`.before-islet`.

## Problemas comuns

| Problema | O que fazer |
| --- | --- |
| O terminal não conhece o comando `islet` | Abra um terminal novo. Os que já estavam abertos não veem o `PATH` atualizado |
| A ilha não aparece | Abra **Islet** no menu Iniciar e rode `islet doctor` |
| A ilha aparece, mas as sessões não | Reinicie a sessão do agente. No Codex, confira o `/hooks` |
| As sessões somem ou param de atualizar | O Controle Inteligente de Aplicativos pode ter bloqueado o `islet-hook.exe`. Veja [acima](#se-o-windows-avisar-ou-bloquear) |
| O iPhone não conecta | Na ilha, em **iPhone**, copie a regra do firewall e rode no PowerShell como administrador |

## Gerar o instalador

Só é preciso em **um** computador. Os outros recebem o `IsletSetup.exe` pronto.

1. Instale o [Git](https://git-scm.com/download/win), o [Python 3.12](https://www.python.org/downloads/)
   (marque a opção de adicionar ao `PATH`) e o [Inno Setup 6](https://jrsoftware.org/isinfo.php).
2. Baixe o código:

   ```powershell
   git clone https://github.com/RafaelRM1/islet C:\islet
   ```

3. Entre na pasta:

   ```powershell
   cd C:\islet
   ```

4. Se a versão Windows ainda não estiver no `main`, troque de branch:

   ```powershell
   git switch windows
   ```

5. Gere:

   ```powershell
   powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
   ```

O resultado é `build\IsletSetup.exe`. Na primeira vez ele baixa os pacotes Python e precisa de
internet. Use uma pasta de caminho curto, como `C:\islet`: o Windows limita os caminhos a 260 caracteres.

## O que ainda não foi testado no Windows

- O envio de uma resposta real pelo WhatsApp.
- O Codex real. O plugin do OpenCode foi testado só com um OpenCode simulado.
- O iPhone, pela rede local ou pelo WireGuard.
- A desinstalação completa.
- Outros computadores além daquele em que esta versão foi feita.
