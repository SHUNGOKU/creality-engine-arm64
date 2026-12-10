# creality-engine-arm64

Compila o motor do [Creality Print](https://github.com/CrealityOfficial/CrealityPrint) (AGPL-3.0) para **Linux ARM64**,
para rodar dentro do **Termux + proot-distro Ubuntu** no celular.

- `.github/workflows/build-engine.yml` — build no runner `ubuntu-24.04-arm` (dependências em cache), teste de fumaça
  (fatiar um cubo de 20 mm com o perfil da Ender-3 V3 SE) e publicação do pacote como Release.
- `tools/flatten_profile.py` — resolve a cadeia `inherits` dos perfis em um JSON único para o modo `--cli`.
- `tools/make_cube.py` — gera o cubo de teste.

Repositório só de build: o código-fonte é o oficial da Creality, sem modificações.
