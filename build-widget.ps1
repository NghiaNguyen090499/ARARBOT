# Mobile City Chat Widget - Build Script (PowerShell)
# Minify va obfuscate widget code

Write-Host "======================================" -ForegroundColor Cyan
Write-Host " Mobile City Widget Build Script" -ForegroundColor Cyan
Write-Host "======================================" -ForegroundColor Cyan
Write-Host ""

# Check if javascript-obfuscator is installed
$obfuscatorInstalled = Get-Command javascript-obfuscator -ErrorAction SilentlyContinue

if (-not $obfuscatorInstalled) {
    Write-Host "[WARNING] javascript-obfuscator chua duoc cai dat" -ForegroundColor Yellow
    Write-Host "Cai dat bang: npm install -g javascript-obfuscator" -ForegroundColor Yellow
    Write-Host ""
    
    $install = Read-Host "Ban co muon cai dat ngay khong? (y/n)"
    
    if ($install -eq "y" -or $install -eq "Y") {
        Write-Host "[INFO] Dang cai dat javascript-obfuscator..." -ForegroundColor Green
        npm install -g javascript-obfuscator
    } else {
        Write-Host "[ERROR] Huy build" -ForegroundColor Red
        exit 1
    }
}

# Input and output files
$INPUT_FILE = "core\static\js\mobilecity-widget.min.js"
$OUTPUT_FILE = "core\static\js\mobilecity-widget.obf.js"

# Check if input file exists
if (-not (Test-Path $INPUT_FILE)) {
    Write-Host "[ERROR] Khong tim thay file: $INPUT_FILE" -ForegroundColor Red
    exit 1
}

Write-Host "[INFO] Input file: $INPUT_FILE" -ForegroundColor White
Write-Host "[INFO] Output file: $OUTPUT_FILE" -ForegroundColor White
Write-Host ""

# Get original file size
$ORIGINAL_SIZE = (Get-Item $INPUT_FILE).Length
$ORIGINAL_SIZE_MB = [math]::Round($ORIGINAL_SIZE / 1KB, 2)
Write-Host "[INFO] Kich thuoc goc: $ORIGINAL_SIZE_MB KB" -ForegroundColor White
Write-Host ""

# Obfuscate
Write-Host "[INFO] Dang obfuscate code..." -ForegroundColor Yellow

$obfuscateArgs = @(
    $INPUT_FILE,
    "--output", $OUTPUT_FILE,
    "--compact", "true",
    "--control-flow-flattening", "true",
    "--control-flow-flattening-threshold", "0.75",
    "--dead-code-injection", "true",
    "--dead-code-injection-threshold", "0.4",
    "--debug-protection", "false",
    "--disable-console-output", "false",
    "--identifier-names-generator", "hexadecimal",
    "--rename-globals", "false",
    "--self-defending", "true",
    "--string-array", "true",
    "--string-array-encoding", "base64",
    "--string-array-threshold", "0.75",
    "--unicode-escape-sequence", "false"
)

& javascript-obfuscator @obfuscateArgs

# Check if obfuscation succeeded
if ($LASTEXITCODE -eq 0) {
    Write-Host "[SUCCESS] Obfuscate thanh cong!" -ForegroundColor Green
    Write-Host ""
    
    # Get obfuscated file size
    $OBF_SIZE = (Get-Item $OUTPUT_FILE).Length
    $OBF_SIZE_MB = [math]::Round($OBF_SIZE / 1KB, 2)
    Write-Host "[INFO] Kich thuoc sau obfuscate: $OBF_SIZE_MB KB" -ForegroundColor White
    
    # Calculate percentage increase
    $INCREASE = [math]::Round((($OBF_SIZE - $ORIGINAL_SIZE) * 100 / $ORIGINAL_SIZE), 0)
    Write-Host "[INFO] Tang: $INCREASE%" -ForegroundColor White
    Write-Host ""
    
    Write-Host "[SUCCESS] Build hoan tat!" -ForegroundColor Green
    Write-Host ""
    Write-Host "Su dung file da obfuscate:" -ForegroundColor Cyan
    Write-Host '<script src="/static/js/mobilecity-widget.obf.js" async></script>' -ForegroundColor Yellow
} else {
    Write-Host "[ERROR] Obfuscate that bai!" -ForegroundColor Red
    exit 1
}

