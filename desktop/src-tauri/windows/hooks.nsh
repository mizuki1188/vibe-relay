; Работающий демон держит свой exe открытым, и установщик не смог бы его заменить.
; Имя процесса своё, поэтому vibe.exe из pip эти команды не задевают.
!macro NSIS_HOOK_PREINSTALL
  nsExec::Exec 'taskkill /F /T /IM vibe-relayd.exe'
  Pop $0
  Sleep 500
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  nsExec::Exec 'taskkill /F /T /IM vibe-relayd.exe'
  Pop $0
  Sleep 500
!macroend
