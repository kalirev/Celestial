#!/usr/bin/env fish
# Run Unsloth's bundled llama-server with the CUDA runtime it needs.
#   fish serve.fish --list-devices            check the GPU is seen
#   fish serve.fish -m model.gguf -ngl 99 -c 4096 --port 8080

set bin ~/.unsloth/llama.cpp/build/bin
# CUDA runtime/cuBLAS that Studio's PyTorch brought along (site-packages/nvidia/*/lib)
set nv (find ~/.unsloth -path '*site-packages/nvidia/*' -name 'lib*.so*' -printf '%h\n' 2>/dev/null | sort -u)
set -gx LD_LIBRARY_PATH (string join : $bin $nv $LD_LIBRARY_PATH)

set missing (ldd $bin/libggml-cuda.so 2>/dev/null | grep "not found")
if test -n "$missing"
    echo "!! libggml-cuda.so still can't find:" >&2
    printf '   %s\n' $missing >&2
end

$bin/llama-server $argv
