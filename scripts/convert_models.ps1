# One-time conversion of the Telugu Whisper model and the NLLB translator to CTranslate2 int8 (in models\).
#   powershell -ExecutionPolicy Bypass -File scripts\convert_models.ps1
#
# Downloads about 3.5 GB (vasista22/whisper-telugu-small ~1 GB, facebook/nllb-200-distilled-600M ~2.5 GB) into a
# temporary cache under models\, plus PyTorch (~1 GB) in a throw-away venv (.convert-venv). VEDA itself never
# needs PyTorch. Delete models\hf and .convert-venv afterwards to get the space back.
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$models = Join-Path $root "models"
$venv = Join-Path $root ".convert-venv"
$py = Join-Path $venv "Scripts\python.exe"
$env:HF_HOME = Join-Path $models "hf"           # keep downloads off a full C: drive
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
$env:TEMP = Join-Path $models "tmp"; New-Item -ItemType Directory -Force $env:TEMP | Out-Null

if (-not (Test-Path $py)) {
    py -3.12 -m venv $venv
    & $py -m pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
    & $py -m pip install --no-cache-dir transformers ctranslate2 sentencepiece safetensors huggingface_hub
}
$convert = Join-Path $venv "Scripts\ct2-transformers-converter.exe"

$telugu = Join-Path $models "whisper\telugu-small-ct2"
if (-not (Test-Path (Join-Path $telugu "model.bin"))) {
    & $convert --model vasista22/whisper-telugu-small --output_dir $telugu --quantization int8 --force
    # the fine-tuned model ships without tokenizer files; it is Whisper small underneath
    & $py -c "from huggingface_hub import hf_hub_download; import shutil, sys; [shutil.copy(hf_hub_download('openai/whisper-small', f), sys.argv[1] + '/' + f) for f in ('tokenizer.json', 'preprocessor_config.json')]" $telugu
}
$nllb = Join-Path $models "nllb-200-distilled-600M-ct2"
if (-not (Test-Path (Join-Path $nllb "model.bin"))) {
    & $convert --model facebook/nllb-200-distilled-600M --output_dir $nllb --copy_files sentencepiece.bpe.model --quantization int8 --force
}
Write-Host "Done. You can delete $($env:HF_HOME), $($env:TEMP) and $venv to free space."
