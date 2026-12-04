# Delux M800 3395 RGB no Linux

[English documentation](README.en.md)
Painel GTK 3 e CLI para configurar o **Delux M800 3395 RGB** com firmware original **Ver11.02**. O painel permite ajustar DPI e suas cores, taxa de consulta, LOD, Motion Sync, Angle Snap, Ripple Control, iluminação RGB, debounce, temporizadores e funções dos botões. A bateria é exibida quando há telemetria disponível.

O painel usa o cabo USB (`1d57:fa7d`) ou o receptor 2,4 GHz (`1d57:fa60`). O PID do receptor é compartilhado com outros mouses. O CLI espera um relatório que identifique o M800 antes de configurar o receptor. A comunicação Bluetooth ainda está pendente. O CLI mantém o backend original dos modelos `248a:5b2e` e `248a:5b2f`.

O receptor testado reporta a revisão `01.14` e opera em USB Full-Speed. Seu endpoint de movimento anuncia intervalo de 1 ms, com teto de 1.000 consultas USB por segundo. A Delux disponibiliza o [M800Pro HighSpeed separadamente](https://www.deluxworld.com/en-service.html?title=m800). O painel mantém as taxas de 125 a 1000 Hz.

A leitura pelo receptor foi confirmada na unidade testada. Durante a gravação de teste, houve respostas intermitentes na releitura de configurações. Use o cabo USB se precisar de uma conexão estável para aplicar um perfil completo.

## Telas do painel

Capturas da interface GTK com dados de exemplo.

![Ajustes de DPI, taxa de consulta e sensor](docs/screenshots/dpi.png)

<details>
<summary>Iluminação, botões e configurações avançadas</summary>

![Controles de efeito, cor, brilho e velocidade do RGB](docs/screenshots/rgb.png)

![Remapeamento de botões e acesso ao editor de macros](docs/screenshots/botoes.png)

![Temporizadores, debounce, Angle Snap e Ripple Control](docs/screenshots/avancado.png)

</details>

![Editor de macros com quatro eventos de teclado](docs/screenshots/macros.png)

## Instalação

Instale as dependências da sua distribuição.

```sh
# Arch Linux / CachyOS
sudo pacman -S --needed base-devel libusb python-gobject gtk3

# Debian / Ubuntu
sudo apt install build-essential pkg-config libusb-1.0-0-dev python3-gi gir1.2-gtk-3.0
```

Clone o repositório e execute na pasta do projeto.

```sh
make
sudo install -m 0644 70-m800pro-drv.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Reconecte o cabo ou o receptor para aplicar a regra udev. Abra o painel na sessão gráfica com:

```sh
python3 m800_gui.py
```

As alterações são enviadas ao clicar em **Aplicar Alterações**. **Atualizar** relê o estado do mouse. A aba **Botões** só habilita a edição quando o mapeamento pode ser lido. O painel protege o clique esquerdo e preserva ações desconhecidas que já estejam configuradas.

- No menu **Perfis**, exporte os ajustes do painel para um arquivo JSON e importe-os em outra sessão. A importação prepara os valores para revisão.
- **Carregar padrões de fábrica** preenche os ajustes e as funções de botão expostos pelo painel com os valores do perfil oficial MS_14. O botão **Aplicar Alterações** grava os campos alterados.
- Na aba **Botões**, use **Atalho…** para combinar uma tecla com Ctrl, Shift, Alt ou Super. A tecla é enviada como código HID e interpretada pelo layout ativo do sistema.
- Para editar uma macro, conecte o mouse por cabo e use **Botões → Macro…**. Adicione os eventos de pressionar e soltar, ajuste a espera após cada evento e use **Aplicar Alterações**. Cada toque do botão executa a sequência uma vez. O editor aceita até 50 eventos e esperas de 0 a 120 ms em passos de 10 ms.
- Exporte o perfil para guardar as sequências editadas e reabri-las depois. O painel lê do mouse qual botão está configurado como macro. A edição da sequência usa o rascunho local ou o perfil importado.

## CLI para o M800 3395 RGB

```sh
./m800pro-drv --m800-rgb get-config
./m800pro-drv --m800-rgb get-bindings
./m800pro-drv --m800-rgb charge
./m800pro-drv --m800-rgb set dpi 400 800 1200 1600 3200 0
./m800pro-drv --m800-rgb set poll 1000
./m800pro-drv --m800-rgb set light 1 6 6 ff0000
./m800pro-drv --m800-rgb set light-timeout 2
./m800pro-drv --m800-rgb set angle-snap on
./m800pro-drv --m800-rgb set ripple-control on
./m800pro-drv --m800-rgb bind MOUSE4 Backward
# Grava A e B no botão lateral, com esperas em milissegundos.
./m800pro-drv --m800-rgb macro MOUSE4 +4:40 -4:100 +5:60 -5:0
```

- `set dpi` e `set dpi-colors` aceitam de cinco a oito valores. O painel mostra os seis níveis exibidos pela interface oficial. Use `0` para desativar um nível de DPI. Os valores positivos vão de 50 a 26000 em incrementos de 50.
- `set light` aceita modo de 0 a 11, brilho de 1 a 8, velocidade de 4 a 8 e cor em `RRGGBB`. Omitir um argumento opcional ou passar `-` preserva o valor atual. O modo `0` desliga a iluminação.
- `set motion-sync on|off` controla o Motion Sync. `motion-wakeup` continua disponível como alias no backend Xenta.
- `list-buttons` e `list-keys` mostram os nomes aceitos por `bind`. `get-bindings` retorna `null` para ações que o CLI ainda não decodifica.
- Mova o mouse se estiver em repouso antes de ler ou aplicar configurações. Se o acesso falhar, confira o cabo, o ID em `lsusb` e a instalação da regra udev.

## Firmware de referência

O pacote analisado foi `M800 3395 流光版本Ver11.02 Upgrade 20240702.rar`. O atualizador se identifica como M800 3395 Ver11.02. Seu recurso BIN 129 contém o descritor USB de `1d57:fa7d` com versão `11.02` e o mesmo descritor da interface HID de configuração do mouse observado no Linux.

O projeto configura o mouse por HID. A distribuição inclui o código-fonte do painel e do CLI, sob a licença do [projeto original](https://github.com/xb-bx/m800-pro-driver/blob/master/LICENSE).
