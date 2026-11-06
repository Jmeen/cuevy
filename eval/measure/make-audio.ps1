# Speak a role-play script (eval/measure/*.json) into a 24 kHz mono WAV with Windows TTS, and
# write the script with the time each turn starts, for eval packs and latency checks.
# The seller is louder (near the laptop), the customer quieter and a little slower.
#   powershell -File eval/measure/make-audio.ps1 -Script eval/measure/roleplay-ko.json -Voice "Microsoft Heami Desktop"
param([string]$Script, [string]$Voice = "Microsoft Heami Desktop", [int]$PauseMs = 1600)

Add-Type -AssemblyName System.Speech
$data = Get-Content $Script -Raw -Encoding utf8 | ConvertFrom-Json
$out = [IO.Path]::ChangeExtension($Script, ".wav")
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$t = 0.0
$parts = @()
$seq = 0
foreach ($turn in $data.turns) {
  $seq += 1
  $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $synth.SelectVoice($Voice)
  if ($turn.speaker -eq "seller") { $synth.Volume = 100; $synth.Rate = 1 } else { $synth.Volume = 45; $synth.Rate = 0 }
  $file = [IO.Path]::Combine([IO.Path]::GetTempPath(), "cuevy-turn-$seq.wav")
  $synth.SetOutputToWaveFile($file, $format)
  $synth.Speak($turn.text)
  $synth.Dispose()
  $bytes = [IO.File]::ReadAllBytes($file)
  $pcm = $bytes[44..($bytes.Length - 1)]
  $seconds = $pcm.Length / 48000.0
  $parts += , @{ seq = $seq; t = [math]::Round($t, 2); end = [math]::Round($t + $seconds, 2); speaker = $turn.speaker; text = $turn.text; pcm = $pcm }
  $t += $seconds + $PauseMs / 1000.0
}
$silence = New-Object byte[] ([int](48000 * $PauseMs / 1000) * 1)
$body = New-Object System.Collections.Generic.List[byte]
$body.AddRange($silence)   # a moment before the first word
foreach ($part in $parts) { $body.AddRange([byte[]]$part.pcm); $body.AddRange($silence) }
$header = New-Object byte[] 44
$enc = [Text.Encoding]::ASCII
[Array]::Copy($enc.GetBytes("RIFF"), 0, $header, 0, 4)
[Array]::Copy([BitConverter]::GetBytes([int](36 + $body.Count)), 0, $header, 4, 4)
[Array]::Copy($enc.GetBytes("WAVEfmt "), 0, $header, 8, 8)
[Array]::Copy([BitConverter]::GetBytes([int]16), 0, $header, 16, 4)
[Array]::Copy([BitConverter]::GetBytes([int16]1), 0, $header, 20, 2)
[Array]::Copy([BitConverter]::GetBytes([int16]1), 0, $header, 22, 2)
[Array]::Copy([BitConverter]::GetBytes([int]24000), 0, $header, 24, 4)
[Array]::Copy([BitConverter]::GetBytes([int]48000), 0, $header, 28, 4)
[Array]::Copy([BitConverter]::GetBytes([int16]2), 0, $header, 32, 2)
[Array]::Copy([BitConverter]::GetBytes([int16]16), 0, $header, 34, 2)
[Array]::Copy($enc.GetBytes("data"), 0, $header, 36, 4)
[Array]::Copy([BitConverter]::GetBytes([int]$body.Count), 0, $header, 40, 4)
$all = New-Object byte[] (44 + $body.Count)
[Array]::Copy($header, $all, 44)
$body.CopyTo($all, 44)
[IO.File]::WriteAllBytes($out, $all)
$lead = $PauseMs / 1000.0
$timeline = $parts | ForEach-Object { [ordered]@{ seq = $_.seq; t = [math]::Round($_.t + $lead, 2); end = [math]::Round($_.end + $lead, 2); speaker = $_.speaker; text = $_.text } }
$timeline | ConvertTo-Json | Set-Content ([IO.Path]::ChangeExtension($Script, ".timeline.json")) -Encoding utf8
"wrote $out ($([math]::Round($all.Length / 48000.0, 1)) s, $($parts.Count) turns)"
