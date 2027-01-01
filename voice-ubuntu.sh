#!/bin/sh
# 声を文字にするWhisperを、自分のフォルダの中だけに入れる（Ubuntu 26.04以降）
set -e
B="$HOME/.local/share/whisper"; M=ggml-large-v3-turbo-q5_0.bin
mkdir -p "$B/deb" "$B/models"; cd "$B/deb"
apt-get download whisper.cpp libwhisper1 libggml0 libggml0-backend-vulkan
for d in *.deb; do dpkg -x "$d" ../root; done
cd ../models
[ -f "$M" ] || { curl -fL -o part "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$M"; mv part "$M"; }
echo "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2  $M" | sha256sum -c
