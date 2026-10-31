' Run scheduled PDF jobs without creating a visible console window.
' Wait for the child so Task Scheduler sees the true exit code.
Option Explicit
Dim fso, sh, root, py, mode, cmd, q, rc
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
py = "C:\Users\73428\AppData\Local\Programs\Python\Python312\python.exe"
q = Chr(34)
If WScript.Arguments.Count <> 1 Then WScript.Quit 64
mode = LCase(WScript.Arguments(0))
Select Case mode
Case "v16"
    cmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " & q & fso.BuildPath(root, "scripts\v16_run_hourly.ps1") & q
Case "ensure"
    cmd = q & py & q & " " & q & fso.BuildPath(root, "scripts\control_pdf_full_bulk.py") & q & " ensure"
Case "surveillance"
    cmd = q & py & q & " " & q & fso.BuildPath(root, "scripts\surveil_pdf_full_bulk_quality.py") & q
Case "v21"
    cmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " & q & fso.BuildPath(root, "scripts\v21_run_hidden.ps1") & q
Case "probe"
    cmd = "cmd.exe /d /c exit 0"
Case Else
    WScript.Quit 64
End Select
sh.CurrentDirectory = root
rc = sh.Run(cmd, 0, True)
WScript.Quit rc
