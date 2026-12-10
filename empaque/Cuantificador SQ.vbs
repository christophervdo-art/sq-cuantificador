' Cuantificador SQ: abre la herramienta en su propia ventana, sin ventana negra.
' Si algo falla, el detalle queda en Documentos\Cuantificador SQ\registro.txt (o usa Cuantificador SQ (con consola).bat).
Set fs = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
d = fs.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = d
sh.Run """" & d & "\python\pythonw.exe"" -I -m cuantificador", 0, False
