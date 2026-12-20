# Additive patch

Apply from an exact checkout of base commit
169980fe9b39798ed17345657a5943676fb15bd5:

```bash
git apply --check /path/to/trusted-evidence.patch
git apply /path/to/trusted-evidence.patch
python3 -I -B trusted-evidence/reproduce.py
```

This patch adds extension code, tests, fixtures, provenance and docs; it changes
none of the 76 upstream files. Large archived runtime logs are supplied in the
complete ZIP rather than duplicated in the patch. Reproduction creates fresh logs.
The patch was actually applied to a fresh baseline and its extension suite run.
