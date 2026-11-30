param(
    [Parameter(Mandatory = $true)][string]$Wav,
    [Parameter(Mandatory = $true)][string]$Out
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech

$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine
try {
    $engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
    $engine.SetInputToWaveFile($Wav)
    $result = $engine.Recognize()
    if ($null -ne $result) { $text = $result.Text } else { $text = '' }
    [IO.File]::WriteAllText($Out, $text, (New-Object Text.UTF8Encoding($false)))
}
finally {
    $engine.Dispose()
}
