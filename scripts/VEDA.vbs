' Start the VEDA tray app (Electron is a GUI app, so no console window appears). Window style 1: style 0 would
' hide the HUD window too. Pin a shortcut to this file (or put one in shell:startup to launch with Windows).
Set fso = CreateObject("Scripting.FileSystemObject")
ui = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName)) & "\ui"
CreateObject("WScript.Shell").Run """" & ui & "\node_modules\electron\dist\electron.exe"" """ & ui & """", 1, False
