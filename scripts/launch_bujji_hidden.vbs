Option Explicit

Dim fso, wsh, scriptDir, rootDir, batPath, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set wsh = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)
batPath = fso.BuildPath(rootDir, "start_bujji.bat")

If fso.FileExists(batPath) Then
    cmd = "cmd.exe /d /c """"" & batPath & """ --startup"""
    wsh.Run cmd, 0, False
End If
