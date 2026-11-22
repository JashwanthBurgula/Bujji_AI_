Option Explicit
Dim fso, wsh, scriptDir, rootDir, ensurePs1, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set wsh = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)
ensurePs1 = fso.BuildPath(scriptDir, "ensure_bujji.ps1")

If fso.FileExists(ensurePs1) Then
    cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & ensurePs1 & """ -Root """ & rootDir & """"
    wsh.Run cmd, 0, False
End If
