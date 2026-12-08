# Run from the portfolio root with Windows PowerShell 5.1.
# Uses the standard .NET charting library; no model or external API is called.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms.DataVisualization
Add-Type -AssemblyName System.Drawing
$record = (Get-Content 'projects/evidence/rfp-inference-review.json' -Raw -Encoding UTF8 | ConvertFrom-Json).early_stopping.test
$chart = New-Object System.Windows.Forms.DataVisualization.Charting.Chart
$chart.Width = 1600
$chart.Height = 900
$chart.BackColor = [System.Drawing.Color]::White
$chart.Font = New-Object System.Drawing.Font('Malgun Gothic', 13)
$area = New-Object System.Windows.Forms.DataVisualization.Charting.ChartArea 'Timing'
$area.BackColor = [System.Drawing.Color]::White
$area.Position = New-Object System.Windows.Forms.DataVisualization.Charting.ElementPosition(6, 23, 88, 53)
$area.AxisX.MajorGrid.Enabled = $false
$area.AxisX.MajorTickMark.Enabled = $false
$area.AxisX.IsReversed = $true
$area.AxisY.Minimum = 0
$area.AxisY.Maximum = 60
$area.AxisY.Interval = 10
$area.AxisY.Title = '18쌍 전체 추론 시간 (초)'
$area.AxisY.MajorGrid.LineColor = [System.Drawing.ColorTranslator]::FromHtml('#E1E8E4')
$area.AxisY.MajorTickMark.Enabled = $false
$area.AxisX.LineColor = [System.Drawing.Color]::Transparent
$area.AxisY.LineColor = [System.Drawing.Color]::Transparent
$chart.ChartAreas.Add($area)
$series = New-Object System.Windows.Forms.DataVisualization.Charting.Series 'Inference'
$series.ChartType = [System.Windows.Forms.DataVisualization.Charting.SeriesChartType]::Bar
$series.IsValueShownAsLabel = $true
$series.Font = New-Object System.Drawing.Font('Malgun Gothic', 17, [System.Drawing.FontStyle]::Bold)
$series['BarLabelStyle'] = 'Outside'
$series['PointWidth'] = '0.45'
$labels = @("상세 설명 생성`n1회 측정", "라벨 확정 후 종료`n3회 중앙값")
$values = @([double]$record.modes.full.median_seconds, [double]$record.modes.fast.median_seconds)
$colors = @('#80918F', '#16644F')
for ($i=0; $i -lt 2; $i++) {
    $index = $series.Points.AddXY($labels[$i], $values[$i])
    $series.Points[$index].Color = [System.Drawing.ColorTranslator]::FromHtml($colors[$i])
    $series.Points[$index].Label = ('{0:F3}초' -f $values[$i])
}
$chart.Series.Add($series)
function Add-ChartTitle($text, $y, $height, $size, $bold) {
    $title = New-Object System.Windows.Forms.DataVisualization.Charting.Title
    $title.Text = $text
    $style = [System.Drawing.FontStyle]::Regular
    if ($bold) { $style = [System.Drawing.FontStyle]::Bold }
    $title.Font = New-Object System.Drawing.Font('Malgun Gothic', $size, $style)
    $title.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#173D31')
    $title.Position = New-Object System.Windows.Forms.DataVisualization.Charting.ElementPosition(6, $y, 88, $height)
    $title.Alignment = [System.Drawing.ContentAlignment]::MiddleLeft
    $chart.Titles.Add($title)
}
Add-ChartTitle 'RFP 관계 분류 · 필요한 출력만 생성' 4 9 25 $true
Add-ChartTitle '동일 18쌍의 판정 유지 · Macro F1 0.9218 · greedy / batch 4' 14 6 15 $false
Add-ChartTitle '모델 로딩·준비 실행·그룹 요약·파일 저장 제외, CUDA 동기화 후 측정' 80 5 12 $false
Add-ChartTitle '고정 순서로 비교한 소규모 반복 평가. 전체 서비스 처리 시간과는 구분합니다.' 86 5 12 $false
Add-ChartTitle '출처: S12-test 기존 실행 JSON · 2026-12-07 시각화 · 신규 GPU 측정 없음' 92 4 11 $false
New-Item -ItemType Directory -Path assets -Force | Out-Null
$chart.SaveImage((Join-Path (Get-Location) 'assets/rfp-inference-time.png'), [System.Windows.Forms.DataVisualization.Charting.ChartImageFormat]::Png)
$chart.Dispose()
Write-Output 'rfp-inference-time.png'
