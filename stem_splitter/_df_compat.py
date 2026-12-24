"""Compatibility shim so `deepfilternet` imports on current torchaudio.

`df.io` does `from torchaudio.backend.common import AudioMetaData` at module
import time. That module was removed from torchaudio (the old backend
dispatch API is gone), so importing `df` at all raises ImportError even
though we never call df's own (also-broken, see audio_io.py) load/save
helpers. `AudioMetaData` is only ever used there as an unenforced type hint,
so a dummy stand-in class is enough to satisfy the import.

Import this module (for its side effect) before any `import df`.
"""
import sys
import types

if "torchaudio.backend.common" not in sys.modules:
    backend_mod = types.ModuleType("torchaudio.backend")
    common_mod = types.ModuleType("torchaudio.backend.common")

    class AudioMetaData:  # noqa: D401 - dummy stand-in, see module docstring
        pass

    common_mod.AudioMetaData = AudioMetaData
    backend_mod.common = common_mod
    sys.modules["torchaudio.backend"] = backend_mod
    sys.modules["torchaudio.backend.common"] = common_mod
