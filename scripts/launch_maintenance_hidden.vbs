' Launch the existing maintenance PowerShell without a visible console.
' Preserve the child exit code so Task Scheduler can report failures.
Option Explicit
Dim fso, sh, root, script, q, cmd, rc
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
script = fso.BuildPath(root, "scripts\operations\maintain.ps1")
If Not fso.FileExists(script) Then WScript.Quit 2
q = Chr(34)
cmd = "powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File " & q & script & q
sh.CurrentDirectory = root
rc = sh.Run(cmd, 0, True)
WScript.Quit rc
