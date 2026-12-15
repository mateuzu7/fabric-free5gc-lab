# FABRIC Free5GC Lab — automatização experimental

> **Estado: versão de desenvolvimento, não validada em um slice FABRIC novo.**
> **Não execute `deploy` no laboratório atual sem revisar manifests/diffs**. O projeto foi construído a partir do tutorial consolidado e dos resultados reais de 14/12/2026, e ainda precisa de uma execução de ponta a ponta na FABRIC.

## Objetivo

Automatizar a implantação **depois** que o usuário cria o slice e configura os IPs da `net1` pelo FABlib. Arquitetura: N1 control-plane + Free5GC, N2 gNB/UE1/Siege, N3 UE2/NGINX, N4 reservada (fora do Kubernetes). Dois SMFs/UPFs, dois assinantes/slices e rotas entre UPFs pela N3 (adaptação experimental, não N9 padronizada).

## Pré-requisitos

- Ubuntu 22.04 nas VMs, kernel 5.15 (o script recusa automaticamente outro kernel).
- Slice e `net1` criados via FABlib; endereços IP **atribuídos dentro das VMs** via `configurar_ips.py`.
- Python 3, git e sudo interativo no usuário `ubuntu`.
- Internet externa para obter imagens e repositórios.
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

O código roda **diretamente em cada VM**; não exige SSH da N1 para N2/N3 (FABRIC pode usar bastion para conexão). A implantação ainda possui **join manual dos workers**, porque não copiamos credenciais via SSH na N1.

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

A ordem será: verificar nós → túnel VXLAN N1 → overlays → MongoDB na N1 → NADs → gtp5g → Free5GC com rotas UPF persistentes → WebUI → cadastrar assinantes pela API → gNB → UE1 + Siege + route-keeper → UE2 + NGINX + route-keeper → ping entre UEs/Internet → HTTP 200.

`--provision` habilita criação de assinantes; por segurança não é automática sem a flag. Alternativamente:

```bash
./lab.sh subscribers
```

A API WebUI foi verificada no código-fonte público, mas **não foi testada com a versão específica da WebUI do seu testbed**. O instalador usa `POST /api/login`, `GET /api/sample`, `GET/POST /api/subscriber/{ueId}/{plmn}`. Se o endpoint ou schema diferirem, a execução interrompe nessa etapa e informa o erro; não escreve no MongoDB diretamente. A amostra JSON da própria instância é usada como modelo. **Os K e OPc em `config/subscribers.example.json` são apenas os conhecidos do laboratório. Não use credenciais reais.**

O Siege nesta versão usa `alpine:3.21` e instala pacotes `siege`, `curl`, `iproute2` quando inicia; pode demorar no primeiro pull. Para experimentos rigorosos, substituir por imagem própria fixada por digest e previamente testada.

## 4. Benchmark autorizado

```bash
./lab.sh benchmark --concurrency 5 --seconds 30
```

O endereço da sessão UE2 é **descoberto**, nunca presumido `.1` ou `.2`. O benchmark usa `siege` no sidecar do UE1 e acesso NGINX no UE2. Esta versão bloqueia concorrências maiores que 100 e execuções acima de 120 s como precaução de validação inicial. Cinco clientes virtuais = **um UE 5G**.

## 5. Status, recuperação e limites

```bash
./lab.sh status
./lab.sh recover
```

`recover` não reinstala componentes; confere se o endereço real N1 coincide com o `InternalIP` do Kubernetes e só então recria configuração dos túneis da N1. Os IPs da N2/N3 são obtidos de `kubectl get node` depois do join. Em caso de mudança de IP de control-plane, o script **para**, pois kube-apiserver/certificados/etcd podem depender do IP antigo. Reaplicar FABlib com o IP original ou reconstruir o cluster em um slice novo é mais seguro que reescrever o IP às cegas.

**Escopo ainda não implementado:** Prometheus, Grafana, coleta de energia, experimentos envolvendo N4, automação de *rejoin* pós-troca de sub-rede, imagens próprias do Siege, provisionamento auditado de assinantes na imagem antiga da WebUI. Esses itens serão módulos seguintes, não devem ser considerados prontos.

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
