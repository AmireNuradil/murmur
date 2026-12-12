# Downloads a Murmur editor model from this repo's GitHub Releases and adds it to Murmur's own
# Ollama model store (data\ollama-models, served on port 11435). Your normal Ollama list is not touched.
#   .\install_editor.ps1                                     -> murmur-editor-v3-15b (default, 1.66 GB VRAM)
#   .\install_editor.ps1 murmur-editor-s05v4-soup-taught     -> the light one (0.55 GB VRAM)
param(
    [string]$Name = "murmur-editor-v3-15b",
    [string]$Repo = "AmireNuradil/murmur",
    [string]$Tag = "models-2026-12-12"
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$dir = Join-Path $root "data\editor-models"
$store = Join-Path $root "data\ollama-models"
New-Item -ItemType Directory -Force $dir, $store | Out-Null

$file = "$Name-q8_0.gguf"
$gguf = Join-Path $dir $file
if (-not (Test-Path $gguf)) {
    Write-Host "Downloading $file ..."
    Invoke-WebRequest "https://github.com/$Repo/releases/download/$Tag/$file" -OutFile "$gguf.part"
    Move-Item "$gguf.part" $gguf
}

$template = Get-Content (Join-Path $root "train\Modelfile.v2") -Raw
$modelfile = Join-Path $dir "Modelfile.$Name"
$template.Replace("./out/murmur-editor-v2-q8_0.gguf", $gguf) | Set-Content $modelfile -Encoding utf8

$env:OLLAMA_HOST = "127.0.0.1:11435"
$server = $null
try { Invoke-RestMethod "http://127.0.0.1:11435/api/version" -TimeoutSec 2 | Out-Null }
catch {
    # Murmur isn't running: start its private server just for this
    $env:OLLAMA_MODELS = $store
    $server = Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden -PassThru
    Start-Sleep 3
}
try { ollama create $Name -f $modelfile }
finally { if ($server) { Stop-Process -Id $server.Id } }
Write-Host "Done. Murmur uses it when Hub -> Settings -> Ollama model is '$Name'."
