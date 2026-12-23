# v2 — 22/12/2026
- Adiciona MediaMTX e FFmpeg no UE2 sem remover NGINX.
- Adiciona GStreamer no UE1 sem remover UERANSIM, Siege ou route-keeper herdados.
- Inclui Dockerfile e preparação/importação local da imagem na N2; suporta informar imagem compatível já publicada.
- Integra teste curto de vídeo ao provisionamento e disponibiliza comando independente de teste e série preliminar de vídeo legítimo.
- Exporta logs, FPS e estatísticas RTP preliminares; preserva valores negativos de perdas brutas.
- Retira valores de autenticação do exemplo distribuído; prepara perfil local sem versioná-lo.
- Inclui testes locais de renderização e parsing, e documentação de instalação.

## Estado da validação
Componentes e pipeline validados manualmente pelo pesquisador: RTSP/TCP, H.264 640×360 a 30 FPS, GStreamer 1.24.2.
Automação: compilação Python, sintaxe shell, geração de YAML, parser de logs e perfil local verificados. Não executada em um slice FABRIC novo, e Kustomize real não foi executado neste ambiente de preparação.

## Fora do escopo desta versão
Coleta de CPU/memória/disco/rede das NFs, Prometheus, instrumentação periódica usando bindings Python e validação de recuperação/baseline repetida.
