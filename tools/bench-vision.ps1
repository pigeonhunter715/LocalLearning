param([int]$Minutes=20)
$ErrorActionPreference='Stop'
$env:PYTHONUTF8='1'
Set-Location -LiteralPath (Join-Path $PSScriptRoot '..')
$deadline=(Get-Date).AddMinutes($Minutes)
while((Get-Date) -lt $deadline){
 $mem=(Get-CimInstance Win32_OperatingSystem)
 $free=[int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits) | Select-Object -First 1)
 if($free -ge 5632 -and $mem.FreePhysicalMemory -gt 4000000 -and $mem.FreeVirtualMemory -gt 5600000){
  Start-Sleep -Seconds 4
  $free=[int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits) | Select-Object -First 1)
  if($free -ge 5632){
   .\.venv\Scripts\python.exe -u tools\model_test.py vision cuda 30 *> logs\vision.log
   Get-Content logs\vision.log -Tail 12
   exit $LASTEXITCODE
  }
 }
 Start-Sleep -Seconds 12
}
Write-Output 'Resource wait timeout'
exit 2
