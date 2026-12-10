' Crea el icono "Cuantificador SQ" en el escritorio (se corre una vez).
Set fs = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
d = fs.GetParentFolderName(WScript.ScriptFullName)
Set s = sh.CreateShortcut(sh.SpecialFolders("Desktop") & "\Cuantificador SQ.lnk")
s.TargetPath = sh.ExpandEnvironmentStrings("%WINDIR%") & "\System32\wscript.exe"
s.Arguments = """" & d & "\Cuantificador SQ.vbs"""
s.WorkingDirectory = d
s.IconLocation = d & "\app\cuantificador\web\icono.ico"
s.Description = "Cuantificador SQ"
s.Save
MsgBox "Listo: el icono Cuantificador SQ quedo en el escritorio.", 64, "Cuantificador SQ"
