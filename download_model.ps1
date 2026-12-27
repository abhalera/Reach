$ErrorActionPreference = "Stop"
$url = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
$destination = Join-Path $PSScriptRoot "hand_landmarker.task"
$temporary = Join-Path ([IO.Path]::GetTempPath()) "Reach-hand-landmarker.task"

if ((Test-Path -LiteralPath $destination) -and (Get-Item -LiteralPath $destination).Length -ge 1MB) {
    Write-Output "Using the existing model at $destination"
    return
}
Invoke-WebRequest -Uri $url -OutFile $temporary
if ((Get-Item -LiteralPath $temporary).Length -lt 1MB) {
    Remove-Item -LiteralPath $temporary -Force
    throw "The downloaded hand-landmarker model is unexpectedly small."
}
Move-Item -LiteralPath $temporary -Destination $destination -Force
Write-Output "Downloaded the MediaPipe hand-landmarker model to $destination"
