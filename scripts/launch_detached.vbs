Option Explicit
Dim wsh, fso, args, workDir, exePath, cmd, i
Set wsh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set args = WScript.Arguments

If args.Count < 2 Then WScript.Quit 1

workDir = args(0)
exePath = args(1)

If workDir <> "" Then
    If fso.FolderExists(workDir) Then
        wsh.CurrentDirectory = workDir
    End If
End If

cmd = """" & exePath & """"
For i = 2 To args.Count - 1
    cmd = cmd & " """ & args(i) & """"
Next

wsh.Run cmd, 0, False
