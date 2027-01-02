#!/bin/sh
# 声を文字にするWhisperを入れる（Ubuntu 26.04以降と、Omarchy などの Arch Linux）
set -e
B="$HOME/.local/share/whisper"; M=ggml-large-v3-turbo-q5_0.bin
mkdir -p "$B/models"
if command -v pacman >/dev/null; then
  sudo pacman -S --needed whisper-cpp ggml-vulkan
  rm -rf "$B/root" "$B/deb"  # Ubuntuから引っ越したときに残る、Ubuntu用の本体。Archでは動かない
else  # Ubuntuは、自分のフォルダの中だけに入れる
  mkdir -p "$B/deb"; cd "$B/deb"
  apt-get download whisper.cpp libwhisper1 libggml0 libggml0-backend-vulkan
  for d in *.deb; do dpkg -x "$d" ../root; done
fi
cd "$B/models"
[ -f "$M" ] || { curl -fL -o part "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$M"; mv part "$M"; }
echo "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2  $M" | sha256sum -c
