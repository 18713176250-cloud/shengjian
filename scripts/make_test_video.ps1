$ErrorActionPreference = "Stop"

$tmp = $env:TEMP
$voiceFile = Join-Path $tmp "sj-voice.wav"
$voice16k = Join-Path $tmp "sj-voice16k.wav"
$output = Join-Path $tmp "shengjian-test.mp4"
$ffmpeg = "C:\ffmpeg\bin\ffmpeg.exe"
$ffprobe = "C:\ffmpeg\bin\ffprobe.exe"

if (-not (Test-Path $ffmpeg)) {
    throw "未找到 FFmpeg：$ffmpeg"
}

Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$chineseVoice = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like "zh-CN*" } | Select-Object -First 1
if ($chineseVoice) {
    $synth.SelectVoice($chineseVoice.VoiceInfo.Name)
    Write-Host "使用中文音色：$($chineseVoice.VoiceInfo.Name)"
} else {
    Write-Warning "未找到中文音色，使用系统默认音色"
}
$synth.SetOutputToWaveFile($voiceFile)
$synth.Speak("大家好，欢迎使用声见。这是一段用于测试语音转写的录音。")
$synth.Dispose()
Write-Host "已生成语音：$voiceFile"

& $ffmpeg -y -i $voiceFile -ac 1 -ar 16000 -c:a pcm_s16le $voice16k
if ($LASTEXITCODE -ne 0) {
    throw "语音转码失败"
}

& $ffmpeg -y -f lavfi -i "color=c=0x1d2433:s=480x270:d=10" -i $voice16k -i "C:\Windows\Media\chimes.wav" -filter_complex "[1:a]atrim=0:5,asetpts=N/SR/TB[a0];[2:a]atrim=0:5,asetpts=N/SR/TB[a1];[a0][a1]concat=n=2:v=0:a=1[a]" -map 0:v -map "[a]" -t 10 -c:v libx264 -pix_fmt yuv420p -c:a aac -ac 1 -ar 16000 $output
if ($LASTEXITCODE -ne 0) {
    throw "测试视频生成失败"
}

Write-Host ""
Write-Host "已生成测试视频：$output"
Write-Host "音视频流检查："
& $ffprobe -v error -show_entries stream=codec_type -of csv=p=0 $output
Write-Host ""
Write-Host "接下来运行："
Write-Host ".\.venv\Scripts\python.exe scripts\e2e_check.py --video `"$output`""