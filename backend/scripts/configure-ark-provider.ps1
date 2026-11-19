param(
    [string]$DefaultModel = "deepseek-v4-1-flash-economy-261017"
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$baseUrl = "https://ark.cn-beijing.volces.com/api/v3"
$model = Read-Host "Ark Model ID [$DefaultModel]"
if ([string]::IsNullOrWhiteSpace($model)) {
    $model = $DefaultModel
}
$model = $model.Trim()

$secureKey = Read-Host "Enter a NEW Ark API Key (input is hidden)" -AsSecureString
if ($secureKey.Length -lt 10) {
    throw "The API Key looks empty or too short."
}

$bstr = [IntPtr]::Zero
$apiKey = $null
$body = $null

try {
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    $apiKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)

    $body = @{
        model = $model
        messages = @(
            @{
                role = "user"
                content = "Reply with exactly: ARK_OK"
            }
        )
        max_tokens = 256
        stream = $false
    } | ConvertTo-Json -Depth 6 -Compress

    Write-Host "Testing Ark Chat Completions..." -ForegroundColor Cyan

    try {
        $request = @{
            UseBasicParsing = $true
            Uri = "$baseUrl/chat/completions"
            Method = "Post"
            Headers = @{
                Authorization = "Bearer $apiKey"
                Accept = "application/json"
            }
            ContentType = "application/json"
            Body = $body
            TimeoutSec = 60
        }
        $response = Invoke-WebRequest @request
    }
    catch {
        $webResponse = $_.Exception.Response
        if ($null -ne $webResponse) {
            $status = [int]$webResponse.StatusCode
            $reader = New-Object System.IO.StreamReader($webResponse.GetResponseStream())
            try {
                $errorBody = $reader.ReadToEnd()
            }
            finally {
                $reader.Dispose()
            }
            throw "Ark API test failed (HTTP $status): $errorBody"
        }
        throw
    }

    $payload = $response.Content | ConvertFrom-Json
    $answer = $null
    if ($payload.choices -and $payload.choices.Count -gt 0) {
        $answer = $payload.choices[0].message.content
    }

    if ([int]$response.StatusCode -ne 200 -or [string]::IsNullOrWhiteSpace([string]$answer)) {
        throw "Ark returned HTTP $([int]$response.StatusCode) without assistant content."
    }

    # Persist only after the live API test succeeds.
    [Environment]::SetEnvironmentVariable("AI_PROVIDER", "ark", "User")
    [Environment]::SetEnvironmentVariable("AI_BASE_URL", $baseUrl, "User")
    [Environment]::SetEnvironmentVariable("AI_API_KEY", $apiKey, "User")
    [Environment]::SetEnvironmentVariable("AI_MODEL", $model, "User")
    [Environment]::SetEnvironmentVariable("AI_PROTOCOL", "openai", "User")

    # Also set the current PowerShell process so a backend started from this
    # window immediately inherits the settings.
    $env:AI_PROVIDER = "ark"
    $env:AI_BASE_URL = $baseUrl
    $env:AI_API_KEY = $apiKey
    $env:AI_MODEL = $model
    $env:AI_PROTOCOL = "openai"

    Write-Host ""
    Write-Host "Ark API test succeeded." -ForegroundColor Green
    Write-Host "Model: $($payload.model)"
    Write-Host "Answer: $answer"
    if ($payload.usage) {
        Write-Host "Total tokens: $($payload.usage.total_tokens)"
    }
    Write-Host "Provider settings saved to the current Windows user environment."
    Write-Host "Restart FastAPI after configuration."
}
finally {
    if ($bstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    $apiKey = $null
    $body = $null
    $secureKey.Dispose()
}
