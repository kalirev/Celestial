#!/usr/bin/env fish
# Why does llama-server run on CPU? Checks every llama-server copy Unsloth installed.

echo "== GPU =="
nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv,noheader

for bin in (find ~/.unsloth -name llama-server -type f 2>/dev/null)
    set dir (dirname $bin)
    echo
    echo "== $bin =="
    echo "-- GPU libraries next to it:"
    ls $dir | grep -iE "cuda|ggml|vulkan"; or echo "   (none)"
    echo "-- devices it can see:"
    $bin --list-devices 2>&1 | tail -8
    echo "-- same, with its own folder on the library path:"
    env LD_LIBRARY_PATH="$dir:$LD_LIBRARY_PATH" $bin --list-devices 2>&1 | tail -8
end
