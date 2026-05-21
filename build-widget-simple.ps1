# Mobile City Chat Widget - Build Script
# Simple version without special characters

Write-Host "=====================================" -ForegroundColor Cyan
Write-Host " Mobile City Widget Builder" -ForegroundColor Cyan
Write-Host "=====================================" -ForegroundColor Cyan
Write-Host ""

# Check if javascript-obfuscator is installed
$obfuscatorInstalled = Get-Command javascript-obfuscator -ErrorAction SilentlyContinue

if (-not $obfuscatorInstalled) {
    Write-Host "[WARNING] javascript-obfuscator not installed" -ForegroundColor Yellow
    Write-Host "Install with: npm install -g javascript-obfuscator" -ForegroundColor Yellow
    Write-Host ""
    
    $install = Read-Host "Do you want to install now? (y/n)"
    
    if ($install -eq "y" -or $install -eq "Y") {
        Write-Host "[INFO] Installing javascript-obfuscator..." -ForegroundColor Green
        npm install -g javascript-obfuscator
    } else {
        Write-Host "[ERROR] Build cancelled" -ForegroundColor Red
        exit 1
    }
}

# Input and output files
$INPUT_FILE = "core\static\js\mobilecity-widget.min.js"
$OUTPUT_FILE = "core\static\js\mobilecity-widget.obf.js"

# Check if input file exists
if (-not (Test-Path $INPUT_FILE)) {
    Write-Host "[ERROR] File not found: $INPUT_FILE" -ForegroundColor Red
    exit 1
}

Write-Host "[INFO] Input file: $INPUT_FILE" -ForegroundColor White
Write-Host "[INFO] Output file: $OUTPUT_FILE" -ForegroundColor White
Write-Host ""

# Get original file size
$ORIGINAL_SIZE = (Get-Item $INPUT_FILE).Length
$ORIGINAL_SIZE_KB = [math]::Round($ORIGINAL_SIZE / 1KB, 2)
Write-Host "[INFO] Original size: $ORIGINAL_SIZE_KB KB" -ForegroundColor White
Write-Host ""

# Obfuscate
Write-Host "[INFO] Obfuscating code..." -ForegroundColor Yellow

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
    Write-Host "[SUCCESS] Obfuscation complete!" -ForegroundColor Green
    Write-Host ""
    
    # Get obfuscated file size
    $OBF_SIZE = (Get-Item $OUTPUT_FILE).Length
    $OBF_SIZE_KB = [math]::Round($OBF_SIZE / 1KB, 2)
    Write-Host "[INFO] Obfuscated size: $OBF_SIZE_KB KB" -ForegroundColor White
    
    # Calculate percentage increase
    $INCREASE = [math]::Round((($OBF_SIZE - $ORIGINAL_SIZE) * 100 / $ORIGINAL_SIZE), 0)
    Write-Host "[INFO] Size increase: $INCREASE%" -ForegroundColor White
    Write-Host ""
    
    Write-Host "[SUCCESS] Build complete!" -ForegroundColor Green
    Write-Host ""
    Write-Host "Use the obfuscated file:" -ForegroundColor Cyan
    Write-Host '<script src="/static/js/mobilecity-widget.obf.js" async></script>' -ForegroundColor Yellow
    Write-Host ""
} else {
    Write-Host "[ERROR] Obfuscation failed!" -ForegroundColor Red
    exit 1
}












