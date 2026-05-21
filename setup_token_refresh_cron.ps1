# Script setup Task Scheduler tự động refresh token cho ChatDash trên Windows
# Usage: .\setup_token_refresh_cron.ps1 [project_path] [python_path]

param(
    [string]$ProjectPath = (Get-Location).Path,
    [string]$PythonPath = (Get-Command python -ErrorAction SilentlyContinue).Source
)

# Colors
function Write-ColorOutput($ForegroundColor) {
    $fc = $host.UI.RawUI.ForegroundColor
    $host.UI.RawUI.ForegroundColor = $ForegroundColor
    if ($args) {
        Write-Output $args
    }
    $host.UI.RawUI.ForegroundColor = $fc
}

Write-ColorOutput Blue "🔧 Setup Task Scheduler Auto-Refresh Token cho ChatDash"
Write-Output "=========================================="
Write-Output ""

# Check if project path exists
if (-not (Test-Path $ProjectPath)) {
    Write-ColorOutput Red "❌ Project path không tồn tại: $ProjectPath"
    exit 1
}

# Check if manage.py exists
if (-not (Test-Path (Join-Path $ProjectPath "manage.py"))) {
    Write-ColorOutput Red "❌ Không tìm thấy manage.py trong: $ProjectPath"
    exit 1
}

# Check if Python exists
if (-not $PythonPath -or -not (Test-Path $PythonPath)) {
    Write-ColorOutput Red "❌ Python không tồn tại. Vui lòng cài đặt Python hoặc chỉ định đường dẫn."
    exit 1
}

Write-ColorOutput Green "✅ Project path: $ProjectPath"
Write-ColorOutput Green "✅ Python path: $PythonPath"
Write-Output ""

# Create log directory
$LogDir = Join-Path $ProjectPath "logs"
if (-not (Test-Path $LogDir)) {
    Write-ColorOutput Yellow "📁 Tạo thư mục log: $LogDir"
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$LogFile = Join-Path $LogDir "token_refresh.log"

# Task name
$TaskName = "ChatDash_AutoRefreshTokens"

# Check if task already exists
$ExistingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

if ($ExistingTask) {
    Write-ColorOutput Yellow "⚠️  Task đã tồn tại. Bạn có muốn cập nhật không? (y/n)"
    $response = Read-Host
    if ($response -match '^[yY]') {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-ColorOutput Green "✅ Task cũ đã được xóa"
    } else {
        Write-ColorOutput Yellow "⚠️  Giữ nguyên task cũ"
        exit 0
    }
}

# Create action
$Action = New-ScheduledTaskAction -Execute $PythonPath -Argument "manage.py auto_refresh_tokens --send-email" -WorkingDirectory $ProjectPath

# Create trigger (daily at 3:00 AM)
$Trigger = New-ScheduledTaskTrigger -Daily -At 3:00AM

# Create settings
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

# Create principal (run as current user)
$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive

# Register task
try {
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Description "Auto-refresh Zalo OA and Facebook Page tokens for ChatDash" | Out-Null
    Write-ColorOutput Green "✅ Task Scheduler đã được setup thành công"
} catch {
    Write-ColorOutput Red "❌ Lỗi khi tạo task: $_"
    Write-ColorOutput Yellow "💡 Bạn có thể cần chạy PowerShell với quyền Administrator"
    exit 1
}

Write-Output ""
Write-ColorOutput Blue "📋 Task đã được setup:"
Write-ColorOutput Yellow "  Tên task: $TaskName"
Write-ColorOutput Yellow "  Thời gian: Mỗi ngày lúc 3:00 AM"
Write-ColorOutput Yellow "  Command: $PythonPath manage.py auto_refresh_tokens --send-email"
Write-Output ""
Write-ColorOutput Green "✅ Hoàn tất!"
Write-Output ""
Write-ColorOutput Blue "💡 Để kiểm tra task:"
Write-Output "  Get-ScheduledTask -TaskName $TaskName"
Write-Output ""
Write-ColorOutput Blue "💡 Để xem log:"
Write-Output "  Get-Content $LogFile -Tail 50 -Wait"
Write-Output ""
Write-ColorOutput Blue "💡 Để test task thủ công:"
Write-Output "  cd $ProjectPath"
Write-Output "  $PythonPath manage.py auto_refresh_tokens --send-email"
Write-Output ""
Write-ColorOutput Blue "💡 Để xóa task:"
Write-Output "  Unregister-ScheduledTask -TaskName $TaskName -Confirm:`$false"


