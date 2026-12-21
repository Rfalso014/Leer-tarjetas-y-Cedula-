' Arranca el servidor del escáner sin ventana (así no se puede cerrar sin querer).
' Si ya está en marcha, no hace nada.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
carpeta = fso.GetParentFolderName(WScript.ScriptFullName)
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
Set procesos = wmi.ExecQuery("SELECT CommandLine FROM Win32_Process WHERE Name='cmd.exe'")
For Each p In procesos
  If Not IsNull(p.CommandLine) Then
    If InStr(1, p.CommandLine, "iniciar_siempre.bat", 1) > 0 Then WScript.Quit
  End If
Next
sh.Run "cmd /c """ & carpeta & "\iniciar_siempre.bat""", 0, False
