# FABRIC Free5GC Lab v2 — automatização experimental com streaming

> **Estado: versão v2 de desenvolvimento. Streaming validado manualmente em 22/12/2026; integração automatizada revisada localmente, ainda não executada em um slice FABRIC novo.**
> **Não execute `deploy` no laboratório atual sem revisar manifests/diffs**. O projeto foi construído a partir do tutorial consolidado e dos resultados reais de 14/12/2026, e ainda precisa de uma execução de ponta a ponta na FABRIC.

## Objetivo

Automatizar a implantação **depois** que o usuário cria o slice e configura os IPs da `net1` pelo FABlib. Arquitetura: N1 control-plane + Free5GC, N2 gNB/UE1/Siege/GStreamer, N3 UE2/NGINX/MediaMTX/FFmpeg, N4 reservada (fora do Kubernetes). Dois SMFs/UPFs, dois assinantes/slices e rotas entre UPFs pela N3 (adaptação experimental, não N9 padronizada).

## Pré-requisitos

- Ubuntu 22.04 nas VMs, kernel 5.15 (o script recusa automaticamente outro kernel).
- Slice e `net1` criados via FABlib; endereços IP **atribuídos dentro das VMs** via `configurar_ips.py`.
- Python 3, git e sudo interativo no usuário `ubuntu`.
- Internet externa para obter imagens e repositórios.
- Docker e ctr na N2 para construir/importar a imagem local GStreamer (ou registro de imagens acessível à N2).
- **Após apt upgrade + reboot, reaplique os endereços da `enp7s0` antes de executar o instalador**. No teste histórico, FABlib `ip_addr_add` não tornou os endereços persistentes. Reaproveite exatamente os endereços do cluster quando se tratar do mesmo slice.
- Salvar backups do MongoDB fora das VMs antes de refazer slices.

## Obter código

Após publicar este projeto no seu repositório:

```bash
git clone https://github.com/mateuzu7/fabric-free5gc-lab.git
cd fabric-free5gc-lab
chmod +x lab.sh
./lab.sh --help
```

O código roda **diretamente em cada VM**; não exige SSH da N1 para N2/N3 (FABRIC pode usar bastion para conexão). Clone a mesma versão do repositório em N1, N2 e N3. A N4 não faz parte do cluster. A implantação ainda possui **join manual dos workers**, porque não copiamos credenciais via SSH na N1.

## 1. Preparar N1 e gerar join

```bash
# N1, já com enp7s0 UP e IP correto
./lab.sh n1-init
```

O comando detecta o IP IPv4 atual de `enp7s0`, prepara `kubeadm-config.yaml`, usa o instalador oficial de `niloysh/testbed-automator`, corrige Flannel para `--iface=enp7s0`, aguarda a API e grava o comando de join em `.state/join-command.sh` (**contém token sensível, modo 600 e ignorado pelo git**).

**Não cole o token no chat nem dê commit nele.** Mostre-o localmente na N1 com `cat .state/join-command.sh`.

## 2. Preparar workers e executar join (manual)

Instale o checkout deste mesmo projeto na **N2** e na **N3**.

```bash
# Terminal da N2
./lab.sh worker-init --node n2
# Depois execute na N2 o sudo kubeadm join produzido pela N1

# Terminal da N3
./lab.sh worker-init --node n3
# Depois execute na N3 o sudo kubeadm join produzido pela N1
```

Na N2, `worker-init --node n2` também constrói/importa a imagem do GStreamer se ela ainda não existir no namespace `k8s.io` do containerd. O processo usa a mesma receita Ubuntu 24.04 validada no laboratório e os binários Docker/ctr, sem alterar os pacotes do host. Caso a preparação falhe (por exemplo, Docker ausente), conclua os pré-requisitos e rode:

```bash
# N2, somente quando necessário
./lab.sh prepare-video-image
```

Se quiser utilizar uma imagem própria em um registro de containers, publique uma imagem compatível com `images/gstreamer/Dockerfile`, use `worker-init --node n2 --skip-video-image` e informe `deploy --video-image REGISTRO/IMAGEM:TAG --provision` na N1. O script não publica imagens nem configura credenciais do registro.

Depois do join, configure os túneis **na N2** com IP atual da N1:

```bash
./lab.sh worker-tunnels --n1-ip IP_ATUAL_ENP7S0_N1
```

Na N3 não criamos túneis OVS na topologia efetivamente validada. A N1 os configura automaticamente na etapa `deploy`.

## 3. Implantar automaticamente o core, assinantes e aplicações

**Somente em slice novo, na N1.** Verifique `kubectl get nodes -o wide` primeiro (N1, N2, N3 em Ready). Os scripts não realizam `reset`, não apagam PVC nem removem namespace.

```bash
# Forneça a senha do WebUI somente em runtime, ou digite no prompt (não versionar)
./lab.sh deploy --provision
```

A ordem será: verificar nós → túnel VXLAN N1 → overlays → MongoDB na N1 → NADs → gtp5g → Free5GC com rotas UPF persistentes → WebUI → cadastrar assinantes pela API → gNB → UE1 + Siege + GStreamer + route-keeper → UE2 + NGINX + MediaMTX + FFmpeg + route-keeper → ping entre UEs/Internet → HTTP 200 → teste de recepção RTSP de 30 segundos e CSV.

`--provision` habilita criação de assinantes; por segurança não é automática sem a flag. Alternativamente:

```bash
./lab.sh subscribers
```

A API WebUI foi verificada no código-fonte público, mas **não foi testada com a versão específica da WebUI do seu testbed**. O instalador usa `POST /api/login`, `GET /api/sample`, `GET/POST /api/subscriber/{ueId}/{plmn}`. Se o endpoint ou schema diferirem, a execução interrompe nessa etapa e informa o erro; não escreve no MongoDB diretamente. A amostra JSON da própria instância é usada como modelo. **Material de autenticação não é distribuído no ZIP v2:** `config/subscribers.example.json` possui campos vazios. O controlador tenta criar `config/subscribers.local.json` (modo 600, ignorado pelo Git) lendo K/OPc dos YAMLs locais dos UEs no checkout upstream. Se o formato ou a identidade diferirem, interrompe; forneça um JSON privado compatível por `--profiles CAMINHO`. Nunca envie o arquivo local ao GitHub.

O Siege nesta versão usa `alpine:3.21` e instala pacotes `siege`, `curl`, `iproute2` quando inicia; pode demorar no primeiro pull. Para experimentos rigorosos, substituir por imagem própria fixada por digest e previamente testada.

## 4. Streaming de vídeo (novo na v2)

```text
N3 / UE2: FFmpeg → MediaMTX (localhost:8554/live)
                         ↓ plano de usuário 5G
N2 / UE1: GStreamer → fakesink + FPS/RTP
```

A implantação gera automaticamente os containers. As versões e os parâmetros reproduzem o teste manual de 22/12/2026: MediaMTX 1.22.1, FFmpeg 8.1.4 observado na imagem 1.22.1-ffmpeg, H.264, 640×360, 30 FPS, bitrate-alvo 500 kbps, vídeo sintético contínuo e RTSP/TCP. A imagem GStreamer foi construída manualmente com versão 1.24.2; futuras reconstruções podem receber atualizações de pacotes. Registre versões/digests reais.

O servidor e o publicador são iniciados automaticamente. O GStreamer permanece ocioso quando não está executando um teste. O comando abaixo descobre os endereços das sessões PDU, confirma a rota do GStreamer e a rota de retorno, abre uma conexão de vídeo e grava resultados. Não recria pods nem altera o estado de provisionamento:

```bash
# N1 dentro do checkout, após deploy/validação
./lab.sh video-test --seconds 30
# após validar a recepção curta, teste legítimo de 10 minutos
./lab.sh video-test --seconds 600
```

Para repetir **somente o teste legítimo de vídeo** sem recriar o cluster, existe também uma série preliminar. Use inicialmente duas repetições curtas:

```bash
./lab.sh video-series --runs 2 --seconds 30 --pause 15
```

Depois de validar resultados e disponibilidade, é possível solicitar dez repetições de 600 s com uma pausa de 60 s via `./lab.sh video-series --runs 10 --seconds 600 --pause 60`. A série salva um índice JSON referenciando cada pasta de resultado, interrompe em falha e não reinicia componentes. A pausa é apenas temporal, não garante recuperação científica entre repetições, e não substitui monitoramento de recursos ou linha de base validada.

A configuração do route-keeper aplica as rotas das redes de UEs dinamicamente. A validação usa o endereço efetivo do UE2, e não um IP fixo. Em um laboratório instalado manualmente sem route-keeper, o teste não altera rotas por conta própria: exige que a rota esteja correta.

Cada execução cria uma pasta `results/video-<UTC>/` contendo:
- `metadata.json` — parâmetros, tempos, resultado preliminar e resumo FPS;
- `fps.csv` — FPS atual/médio e contadores reportados pelo sink;
- `rtp.csv` — estatísticas RTP do emissor remoto, incl. bitrate, jitter convertido e perdas brutas;
- `gstreamer.log` e, após êxito, `mediamtx.log` — evidência bruta.

Os CSVs são derivados das linhas verbosas do GStreamer, com horários de chegada à N1, não do relógio interno do cliente. As amostras RTP não são necessariamente periódicas. `packets_lost_raw` pode ser negativo; TCP pode mascarar perdas por retransmissão. Não confundir buffering de 200 ms com latência ponta a ponta. `preliminary_pass` significa recepção de quadros e estatísticas RTP sem erro explícito, não uma baseline científica validada. Ainda faltam o coletor GStreamer via API Python, a sincronização rigorosa do tempo, monitoramento de NFs, procedimento de recuperação e testes repetidos. O código 124 do timeout é esperado quando o período termina normalmente.

### Ver o vídeo (opcional)

Na N1, `kubectl port-forward -n free5gc deployment/ueransim-ue2 8554:8554` e, no computador local, acrescente `-L 8554:127.0.0.1:8554` à conexão SSH normal da N1. Abra `rtsp://127.0.0.1:8554/live` em um cliente RTSP/TCP. Esta visualização não percorre o plano de usuário 5G; não a utilize para medir o experimento.

## 5. Benchmark autorizado

```bash
./lab.sh benchmark --concurrency 5 --seconds 30
```

O endereço da sessão UE2 é **descoberto**, nunca presumido `.1` ou `.2`. O benchmark usa `siege` no sidecar do UE1 e acesso NGINX no UE2. Esta versão bloqueia concorrências maiores que 100 e execuções acima de 120 s como precaução de validação inicial. Cinco clientes virtuais = **um UE 5G**.

## 6. Status, recuperação e limites

```bash
./lab.sh status
./lab.sh recover
```

`recover` não reinstala componentes; confere se o endereço real N1 coincide com o `InternalIP` do Kubernetes e só então recria configuração dos túneis da N1. Os IPs da N2/N3 são obtidos de `kubectl get node` depois do join. Em caso de mudança de IP de control-plane, o script **para**, pois kube-apiserver/certificados/etcd podem depender do IP antigo. Reaplicar FABlib com o IP original ou reconstruir o cluster em um slice novo é mais seguro que reescrever o IP às cegas.

**Escopo ainda não implementado:** Prometheus, Grafana, coleta de energia, experimentos envolvendo N4, automação de *rejoin* pós-troca de sub-rede, imagens próprias do Siege, provisionamento auditado de assinantes na imagem antiga da WebUI, coleta periódica via API Python, recuperação experimental validada e orquestração completa de experimentos. Esses itens serão módulos seguintes, não devem ser considerados prontos.

## Proteções

- Não usa `kubeadm reset`, `kubectl delete namespace`, `kubectl delete pvc` ou `apt upgrade` automaticamente.
- `deploy` é bloqueado se já existe o Deployment UE1 (para proteger laboratório funcional); `--allow-existing` só após revisão cuidadosa de backup e diff.
- Verifica kernel, IP, readiness dos nós/deployments, interface TUN de cada UE, saída das rotas e HTTP antes de declarar êxito.
- Fail-fast, timeout nos testes, logs em `logs/` e código de retorno diferente de zero em falhas.
- Configura o túnel OVS apenas com IPs atuais (nós `n1/n2/n3`); N4 fica fora do cluster.
- **Aviso para pesquisa:** o caminho de roteamento IP inter-UPF pela interface N3 é uma adaptação experimental, não implementação de N9 nem isolamento padronizado entre slices.

## Principais fontes

- https://github.com/niloysh/testbed-automator
- https://github.com/niloysh/free5gc-k8s
- https://github.com/free5gc/webconsole
- Tutorial consolidado do experimento (03/11/2026), complementado pelos testes de 14/12/2026.

## Próxima validação no slice de teste

1. Revisar scripts dos upstream na versão concreta clonada, especialmente eventual prompt interativo do `install.sh` e sua compatibilidade com Ubuntu 22.04 atualizado.
2. Rodar `n1-init` e `worker-init` em slice recém-criado; testar comunicação TCP/UDP na rede de dados.
3. Executar `kubectl kustomize` em overlays gerados e inspecionar diferenças **antes do apply** em clusters existentes.
4. Testar API de assinantes, confirmar PDU dos dois UEs, ping e HTTP 200 após reinícios.
5. Fixar versões/commits dos dois repositórios upstream e imagens para experimentos reproduzíveis.
6. Confirmar o vídeo e os dois CSVs com `./lab.sh video-test --seconds 30`; só depois executar 600 segundos.
7. Verificar saúde e recursos das NFs antes de considerar o ambiente pronto para as medições científicas.

## Testes locais

```bash
python3 tests/test_profile.py
python3 tests/test_private_profile.py
python3 tests/test_render.py
python3 tests/test_video.py
python3 -m compileall -q scripts tests
```

Quando PyYAML está instalado, o teste dos overlays também verifica YAML sintaticamente. Esses testes não substituem a validação em um cluster real. O parser foi conferido adicionalmente com o log do teste real de 22/12/2026 (29 amostras FPS e 17 RTP); o log bruto do usuário não está incluído neste ZIP.

## Publicar esta versão em seu GitHub

Extraia o ZIP. Use os arquivos da pasta `fabric-free5gc-lab-v2/` como conteúdo da raiz do seu repositório, mantendo o histórico existente (não sobrescreva o diretório `.git`). Revise o diff e faça um commit. Confirme que `.state/`, `logs/`, `results/`, `config/subscribers.local.json`, arquivos TAR e segredos não estão no commit. Não publique backups ou arquivos de configuração de uma instância ativa.

Em slices novos, clone o checkout atualizado em cada VM e siga as etapas 1–3. Não aplique esta versão automaticamente ao cluster funcional atual: ela é destinada em primeira instância ao provisionamento de um novo slice.

