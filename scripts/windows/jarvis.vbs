' Jarvis desktop launcher for Windows + WSL.
' Starts the Flask server inside WSL with no console window, then opens Jarvis
' in an Edge app window (its own window, no address bar).
'
'   wscript jarvis.vbs              start the server if needed, open the app window
'   wscript jarvis.vbs /background  only start the server (used at Windows login)
'
' install.ps1 copies this file to %USERPROFILE%\Jarvis and makes the shortcuts.
' Change the three constants below if your WSL distro, repo path or port differ.
Option Explicit

Const DISTRO = "Ubuntu"
Const REPO = "~/workspaces/jarvis"
Const PORT = 5000

Dim url, sh, i
url = "http://127.0.0.1:" & PORT & "/"
Set sh = CreateObject("WScript.Shell")

Function IsUp()
  Dim http
  IsUp = False
  On Error Resume Next
  Set http = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  http.setTimeouts 1000, 1000, 1000, 2000
  http.open "GET", url & "plan", False
  http.send
  If Err.Number = 0 Then IsUp = (http.status = 200)
  On Error GoTo 0
End Function

If Not IsUp() Then
  ' window style 0 = hidden; the wsl.exe process lives as long as the server
  sh.Run "wsl.exe -d " & DISTRO & " -- bash -lc ""cd " & REPO & _
         " && PORT=" & PORT & " exec .venv/bin/python -m jarvis.web.app""", 0, False
  For i = 1 To 60
    WScript.Sleep 500
    If IsUp() Then Exit For
  Next
End If

If WScript.Arguments.Count > 0 Then
  If LCase(WScript.Arguments(0)) = "/background" Then WScript.Quit
End If

If IsUp() Then
  sh.Run "cmd /c start """" msedge --app=" & url & "plan --window-size=1100,880", 0, False
Else
  MsgBox "Jarvis 서버를 시작하지 못했습니다." & vbCrLf & _
         "WSL 배포판(" & DISTRO & ")과 저장소 경로(" & REPO & ")를 확인해 주세요.", 48, "Jarvis"
End If
