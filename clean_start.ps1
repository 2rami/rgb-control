$ErrorActionPreference = 'SilentlyContinue'

Write-Output "=== 1. Razer 서비스 중지 ==="
Get-Service | Where-Object { $_.Name -match 'Razer' -and $_.Status -eq 'Running' } | ForEach-Object {
    Write-Output "  중지: $($_.Name)"
    Stop-Service -Name $_.Name -Force
}

Write-Output ""
Write-Output "=== 2. RGB 프로그램 종료 ==="
# G HUB(lghub)는 죽이지 않는다. 마이크 보정·스피커 서라운드·마우스 설정이 거기 있고,
# 스피커 조명은 g560.py 가 G HUB 와 같이 떠 있는 채로 쓴다.
$targets = @('NZXT CAM','cam_helper',
             'RazerAppEngine','RazerExperienceService','razer_elevation_service','RazerCentralService')
foreach ($t in $targets) {
    Get-Process -Name $t -ErrorAction SilentlyContinue | ForEach-Object {
        Write-Output "  종료: $($_.ProcessName) (PID $($_.Id))"
        Stop-Process -Id $_.Id -Force
    }
}

Start-Sleep -Seconds 3

Write-Output ""
Write-Output "=== 3. 남은 RGB 프로그램 확인 ==="
$left = Get-Process | Where-Object { $_.ProcessName -match 'Razer|NZXT|cam_helper' }
if ($left) { $left | Select-Object Id, ProcessName | Format-Table -AutoSize | Out-String | Write-Output }
else { Write-Output "  없음 - 깨끗함" }

Write-Output ""
Write-Output "=== 4. OpenRGB 재시작 (장치 재감지) ==="
Get-Process OpenRGB -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2
Start-Process -FilePath "C:\Program Files\OpenRGB\OpenRGB.exe" -ArgumentList "--server"
Write-Output "  OpenRGB 시작됨. 장치 감지에 약 30초 걸립니다."
