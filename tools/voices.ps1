$ErrorActionPreference='Stop'
$base=Join-Path $PSScriptRoot '..\samples'
Add-Type -AssemblyName System.Speech
$tests=@(
@{id='zh1';voice='Microsoft Huihui Desktop';text='镜头缓慢推近，人物停止脚步，背景逐渐变得模糊。'},
@{id='zh2';voice='Microsoft Huihui Desktop';text='打开设置，选择视频分辨率，然后点击保存。'},
@{id='zh3';voice='Microsoft Huihui Desktop';text='请在明天下午三点之前完成这份学习报告。'},
@{id='en1';voice='Microsoft Zira Desktop';text='The camera moves slowly to the right as the actor turns around.'},
@{id='en2';voice='Microsoft Zira Desktop';text='Open the settings menu and change the video resolution.'},
@{id='en3';voice='Microsoft Zira Desktop';text='The library keeps a record of every source and its publication date.'})
foreach($item in $tests){
 $s=New-Object System.Speech.Synthesis.SpeechSynthesizer
 try {
  $s.SelectVoice($item.voice)
  $s.SetOutputToWaveFile((Join-Path $base ($item.id+'.wav')))
  $s.Speak($item.text)
 } finally { $s.Dispose() }
}
$tests | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $base 'speech.json') -Encoding UTF8
