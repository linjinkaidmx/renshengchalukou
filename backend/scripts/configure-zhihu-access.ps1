# Configure Zhihu Access Secret for the local game backend and zhihu-cli.
# The secret is read as SecureString, sent to zhihu-cli over stdin, and never
# written to a project file or included in a command-line argument.

$ErrorActionPreference = "Stop"

$cli = (Get-Command "zhihu-cli" -ErrorAction SilentlyContinue).Source
if (-not $cli) {
    $fallback = "D:\Tools\ZhihuCLI\current\zhihu-cli.exe"
    if (Test-Path -LiteralPath $fallback) {
        $cli = $fallback
    } else {
        throw "找不到 zhihu-cli.exe。请先安装知乎开放平台 CLI。"
    }
}

$secureSecret = Read-Host "请输入知乎开放平台 Access Secret（输入内容不会显示）" -AsSecureString
if ($secureSecret.Length -lt 8) {
    throw "Access Secret 看起来为空或长度异常，未修改现有配置。"
}

$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureSecret)
$secret = $null
try {
    $secret = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)

    # Validate first and save to Windows Credential Manager through zhihu-cli.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $cli
    $psi.Arguments = "auth set --secret-stdin"
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()
    $proc.StandardInput.Write($secret)
    $proc.StandardInput.Close()
    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()

    if ($proc.ExitCode -ne 0) {
        if ($stdout) { Write-Output $stdout }
        if ($stderr) { Write-Output $stderr }
        throw "知乎 CLI 在线验证失败；没有写入新的后端环境变量。请检查 Access Secret 是否正确、账号是否开通相关能力。"
    }

    # Keep this key as the primary key and append it to the backend rotation pool.
    $existingPool = [Environment]::GetEnvironmentVariable("ZHIHU_ACCESS_SECRETS", "User")
    $existingPrimary = [Environment]::GetEnvironmentVariable("ZHIHU_ACCESS_SECRET", "User")
    $poolItems = @($secret)
    if (-not [string]::IsNullOrWhiteSpace($existingPrimary)) {
        $poolItems += $existingPrimary
    }
    if (-not [string]::IsNullOrWhiteSpace($existingPool)) {
        $poolItems += @($existingPool -split '[;,\r\n]+' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    }
    $uniquePool = @($poolItems | ForEach-Object { $_.Trim() } | Select-Object -Unique)

    [Environment]::SetEnvironmentVariable("ZHIHU_ACCESS_SECRET", $secret, "User")
    [Environment]::SetEnvironmentVariable("ZHIHU_ACCESS_SECRETS", ($uniquePool -join ";"), "User")
    [Environment]::SetEnvironmentVariable("ZHIHU_ACCESS_SECRET", $secret, "Process")
    [Environment]::SetEnvironmentVariable("ZHIHU_ACCESS_SECRETS", ($uniquePool -join ";"), "Process")
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable("LLM_PROVIDER_ORDER", "User"))) {
        [Environment]::SetEnvironmentVariable("LLM_PROVIDER_ORDER", "zhida,ark,deepseek", "User")
        $env:LLM_PROVIDER_ORDER = "zhida,ark,deepseek"
    }

    Write-Output "Access Secret 已通过知乎 CLI 在线验证。"
    Write-Output "已保存到 Windows Credential Manager，并加入后端知乎搜索/直答 Key 池。"
    Write-Output "正在核验账号状态与直答/搜索额度……"

    & $cli auth status --verify
    if ($LASTEXITCODE -ne 0) {
        throw "Access Secret 已保存，但 auth status --verify 未通过。"
    }

    & $cli quota --api-id zhida_openai --api-id zhihu_search --pretty
    if ($LASTEXITCODE -ne 0) {
        throw "凭证已保存，但额度查询失败；请查看上方 CLI 错误。"
    }

    Write-Output ""
    Write-Output "配置完成。默认大模型顺序为：知乎直答 -> 火山方舟 -> DeepSeek。请重启 FastAPI 使新配置生效。"
}
finally {
    if ($ptr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
    $secret = $null
    $secureSecret = $null
}
