' Double-click launcher for ExiliumPilot Desktop App (no black console window).
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
exePackaged = fso.BuildPath(rootDir, "dist\ExiliumPilot\ExiliumPilot.exe")
exeVenv = fso.BuildPath(rootDir, ".venv\Scripts\exilium-app.exe")

shell.CurrentDirectory = rootDir

If fso.FileExists(exePackaged) Then
    shell.Run Chr(34) & exePackaged & Chr(34), 1, False
ElseIf fso.FileExists(exeVenv) Then
    shell.Run Chr(34) & exeVenv & Chr(34), 0, False
Else
    MsgBox "ExiliumPilot executable not found." & vbCrLf & vbCrLf & _
           "Please run `uv sync --dev` or `scripts\build_app.ps1` first.", _
           vbExclamation, "ExiliumPilot Launcher"
End If
