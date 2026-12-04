# Builds IsletSetup.exe. Needs Python 3.12 and Inno Setup 6; people who install Islet need neither.
#
#   powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
#
# -HookOnly   just compile build\islet-hook.exe, which is all the tests need
# -Work       where the Python environment and temporary files go (use a short path if this
#             folder's is long: Windows limits paths to 260 characters)
param([switch]$HookOnly, [string]$Work, [string]$Python = "python")
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$build = "$root\build"
if (-not $Work) { $Work = "$build\work" }
New-Item -ItemType Directory -Force $build, $Work | Out-Null

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    $ErrorActionPreference = "Continue"  # programs also log to stderr; only the exit code counts
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with code $LASTEXITCODE" }
}

# Icon: the app's own PNG at the sizes Windows asks for.
Add-Type -AssemblyName System.Drawing
$source = [System.Drawing.Image]::FromFile("$root\islet\web\icon.png")
$images = foreach ($size in 16, 24, 32, 48, 64, 256) {
    $bitmap = New-Object System.Drawing.Bitmap $size, $size
    $canvas = [System.Drawing.Graphics]::FromImage($bitmap)
    $canvas.InterpolationMode = "HighQualityBicubic"
    $canvas.PixelOffsetMode = "HighQuality"
    $canvas.DrawImage($source, 0, 0, $size, $size)
    $memory = New-Object System.IO.MemoryStream
    $bitmap.Save($memory, [System.Drawing.Imaging.ImageFormat]::Png)
    $canvas.Dispose(); $bitmap.Dispose()
    @{ Size = $size; Data = $memory.ToArray() }
}
$source.Dispose()
$file = New-Object System.IO.MemoryStream
$writer = New-Object System.IO.BinaryWriter $file
$writer.Write([uint16]0); $writer.Write([uint16]1); $writer.Write([uint16]$images.Count)
$offset = 6 + 16 * $images.Count
foreach ($image in $images) {
    $edge = [byte]($image.Size % 256)  # 0 means 256
    $writer.Write($edge); $writer.Write($edge); $writer.Write([uint16]0); $writer.Write([uint16]1); $writer.Write([uint16]32)
    $writer.Write([uint32]$image.Data.Length); $writer.Write([uint32]$offset)
    $offset += $image.Data.Length
}
foreach ($image in $images) { $writer.Write([byte[]]$image.Data) }
[System.IO.File]::WriteAllBytes("$build\islet.ico", $file.ToArray())

$version = [regex]::Match([System.IO.File]::ReadAllText("$root\islet\__init__.py"), '__version__ = "([^"]+)"').Groups[1].Value

# The hook, with the compiler that comes with Windows.
$about = "using System.Reflection;`n[assembly: AssemblyTitle(`"Islet hook`")] [assembly: AssemblyProduct(`"Islet`")] [assembly: AssemblyCompany(`"Islet`")]`n" +
    "[assembly: AssemblyCopyright(`"MIT License, RafaelRM1`")] [assembly: AssemblyVersion(`"$version.0`")] [assembly: AssemblyFileVersion(`"$version.0`")] [assembly: AssemblyInformationalVersion(`"$version`")]`n"
[System.IO.File]::WriteAllText("$build\about.cs", $about)
Invoke-Checked "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" @(
    "/nologo", "/target:exe", "/platform:anycpu", "/optimize+", "/win32icon:$build\islet.ico", "/out:$build\islet-hook.exe", "$build\about.cs", "$root\islet\hooks\islet-hook.cs")
if ($HookOnly) { return }

$venv = "$Work\venv"
if (-not (Test-Path "$venv\Scripts\python.exe")) { Invoke-Checked $Python @("-m", "venv", $venv) }
$py = "$venv\Scripts\python.exe"
Invoke-Checked $py @("-m", "pip", "install", "--disable-pip-version-check", "--quiet", "--no-deps", "-r", "$PSScriptRoot\requirements.txt")
Invoke-Checked $py @("-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--distpath", "$Work\dist", "--workpath", "$Work\pyinstaller", "$PSScriptRoot\islet.spec")
Copy-Item "$build\islet-hook.exe" "$Work\dist\Islet\"

$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 was not found. Get it from https://jrsoftware.org/isinfo.php" }
Invoke-Checked $iscc @("/Qp", "/DVersion=$version", "/DFiles=$Work\dist\Islet", "/DIcon=$build\islet.ico", "/O$build", "$PSScriptRoot\islet.iss")
Get-Item "$build\IsletSetup.exe" | Select-Object FullName, Length
