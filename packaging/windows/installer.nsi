; osintpeek-setup.exe: an ordinary Windows installer. Everything the program needs is inside, so it
; downloads nothing, and it installs for the current user, so it asks for no administrator.
; build_windows.py calls it with VERSION, NUMBERS, TREE (the files), side.bmp beside it, SITES (the lists of sites), ICON and OUT.
Unicode true
SetDatablockOptimize off ; else it compares every file with all before it, for many minutes
ManifestDPIAware true
ManifestSupportedOS all
!ifdef FAST
  SetCompressor zlib
!else
  SetCompressor lzma
  SetCompressorDictSize 64
!endif
!include MUI2.nsh
!include x64.nsh
!include WinVer.nsh
!include FileFunc.nsh

Name "OsintPeek"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\OsintPeek"
RequestExecutionLevel user
BrandingText "OsintPeek ${VERSION}"
VIProductVersion "${NUMBERS}"
VIAddVersionKey "ProductName" "OsintPeek"
VIAddVersionKey "FileDescription" "OsintPeek setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "MIT License"
!define ENTRY "Software\Microsoft\Windows\CurrentVersion\Uninstall\OsintPeek"

!define NOTIFIER "Software\Classes\AppUserModelId\osintpeek" ; the name and the picture on its notifications
!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_WELCOMEFINISHPAGE_BITMAP side.bmp
!define MUI_UNWELCOMEFINISHPAGE_BITMAP side.bmp
!define MUI_WELCOMEPAGE_TEXT "$(WELCOME)"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_FINISHPAGE_RUN "$INSTDIR\osintpeek.exe"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!define MUI_PAGE_CUSTOMFUNCTION_PRE un.skip_when_sure
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!define MUI_FINISHPAGE_TEXT "$(REMOVED)"
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "English" ; Windows chooses; this one where none fits
!insertmacro MUI_LANGUAGE "Arabic"
!insertmacro MUI_LANGUAGE "French"
!insertmacro MUI_LANGUAGE "Spanish"

!macro Say name en ar fr es
  LangString ${name} ${LANG_ENGLISH} "${en}"
  LangString ${name} ${LANG_ARABIC} "${ar}"
  LangString ${name} ${LANG_FRENCH} "${fr}"
  LangString ${name} ${LANG_SPANISH} "${es}"
!macroend
; Until version 0.15 the program was called usertrace. That one is replaced; the user's searches, settings
; and lists stay in its folders and are used further.
!define OLD_ENTRY "Software\Microsoft\Windows\CurrentVersion\Uninstall\usertrace"
Var FOLDER ; of the searches, in the folder of the user
Var LISTS ; of the site lists, in LOCALAPPDATA
!macro Folders un
Function ${un}folders
  StrCpy $FOLDER "osintpeek"
  IfFileExists "$PROFILE\osintpeek\results\*.*" lists
  IfFileExists "$PROFILE\usertrace\results\*.*" 0 lists
  StrCpy $FOLDER "usertrace"
  lists:
  StrCpy $LISTS "osintpeek"
  IfFileExists "$LOCALAPPDATA\osintpeek\sites.d\*.*" done
  IfFileExists "$LOCALAPPDATA\usertrace\sites.d\*.*" 0 done
  StrCpy $LISTS "usertrace"
  done:
FunctionEnd
!macroend
!insertmacro Folders ""
!insertmacro Folders "un."

!insertmacro Say OLD "OsintPeek needs 64-bit Windows 10 (version 1809) or newer." \
  "يحتاج OsintPeek إلى ويندوز 10 (إصدار 1809) أو أحدث، بنظام 64 بت." \
  "OsintPeek a besoin de Windows 10 (version 1809) ou plus récent, en 64 bits." \
  "OsintPeek necesita Windows 10 (versión 1809) o posterior, de 64 bits."
!insertmacro Say OPEN "OsintPeek is open. Close it, then press Retry." \
  "البرنامج مفتوح. أغلقه ثم اضغط إعادة المحاولة." \
  "OsintPeek est ouvert. Fermez-le, puis choisissez Réessayer." \
  "OsintPeek está abierto. Ciérrelo y pulse Reintentar."
!insertmacro Say WELCOME "OsintPeek finds the public accounts of a username, in its own window.$\r$\n$\r$\nEverything it needs is in this file. It is installed for you only, without an administrator, and nothing else on this computer is changed." \
  "يجد OsintPeek الحسابات العامة لاسم مستخدم، في نافذته الخاصة.$\r$\n$\r$\nكل ما يحتاجه موجود في هذا الملف. التثبيت لحسابك فقط من دون صلاحيات المسؤول، ولا يتغير شيء آخر في هذا الجهاز." \
  "OsintPeek trouve les comptes publics d'un nom d'utilisateur, dans sa propre fenêtre.$\r$\n$\r$\nTout ce dont il a besoin est dans ce fichier. Il est installé pour vous seul, sans administrateur, et rien d'autre n'est modifié sur cet ordinateur." \
  "OsintPeek encuentra las cuentas públicas de un nombre de usuario, en su propia ventana.$\r$\n$\r$\nTodo lo que necesita está en este archivo. Se instala solo para usted, sin administrador, y no cambia nada más en este equipo."
!insertmacro Say DESKTOP "Shortcut on the desktop" "اختصار على سطح المكتب" "Raccourci sur le bureau" "Acceso directo en el escritorio"
!insertmacro Say PROGRAM "OsintPeek and everything it needs" "البرنامج وكل ما يحتاجه" "OsintPeek et tout ce dont il a besoin" "OsintPeek y todo lo que necesita"
!insertmacro Say REMOVED "OsintPeek has been removed. Your searches stay in the folder $FOLDER of your user folder." \
  "أزيل البرنامج. أبحاثك باقية في المجلد $FOLDER داخل مجلد المستخدم." \
  "OsintPeek a été supprimé. Vos recherches restent dans le dossier $FOLDER de votre dossier utilisateur." \
  "Se ha eliminado OsintPeek. Sus búsquedas siguen en la carpeta $FOLDER de su carpeta de usuario."
!insertmacro Say BROKEN "Some files could not be written. Restart the computer and try again." \
  "تعذرت كتابة بعض الملفات. أعد تشغيل الجهاز ثم حاول مرة أخرى." \
  "Certains fichiers n'ont pas pu être écrits. Redémarrez l'ordinateur et réessayez." \
  "No se pudieron escribir algunos archivos. Reinicie el equipo e inténtelo de nuevo."

; A program that runs cannot be opened for writing. The starter may outlive Python: it shows the errors.
!macro WaitUntilClosed un
Function ${un}wait_until_closed
  StrCpy $1 0 ; $4: the folder, $5: the name of the starter
  again:
    StrCpy $3 "$4\python\python.exe"
    IfFileExists $3 0 starter
    ClearErrors
    FileOpen $0 $3 a
    IfErrors busy
    FileClose $0
  starter:
    StrCpy $3 "$4\$5.exe"
    IfFileExists $3 0 closed
    ClearErrors
    FileOpen $0 $3 a
    IfErrors busy
    FileClose $0
    Goto closed
  busy:
    IntOp $1 $1 + 1
    Sleep 500
    IntCmp $1 $2 0 again 0 ; $2 half seconds without a question
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(OPEN)" /SD IDCANCEL IDRETRY again
    SetErrorLevel 2
    Quit
  closed:
FunctionEnd
!macroend
!insertmacro WaitUntilClosed ""
!insertmacro WaitUntilClosed "un."

; Only what this installer brings is ever deleted, never the folder with whatever else is in it.
!macro RemoveProgram folder name
  RMDir /r "${folder}\python"
  RMDir /r "${folder}\browsers"
  RMDir /r "${folder}\bin"
  Delete "${folder}\${name}.exe"
  Delete "${folder}\${name}.ico"
  Delete "${folder}\.${name}-app"
!macroend

Function .onInit
  ; It needs some seconds to appear, so it is easily started twice.
  System::Call 'kernel32::CreateMutex(p 0, i 0, t "osintpeek-setup") p .r1 ?e'
  Pop $0
  ${If} $0 = 183 ; there is one already
    FindWindow $0 "#32770" "$(^SetupCaption)"
    System::Call 'user32::SetForegroundWindow(p r0)'
    Quit
  ${EndIf}
  ${Unless} ${RunningX64}
  ${OrUnless} ${AtLeastWin10}
  ${OrUnless} ${AtLeastBuild} 17763
    MessageBox MB_ICONSTOP "$(OLD)" /SD IDOK
    SetErrorLevel 3
    Quit
  ${EndUnless}
FunctionEnd

Section "$(PROGRAM)" main
  SectionIn RO
  StrCpy $2 2
  StrCpy $4 "$INSTDIR"
  StrCpy $5 "osintpeek"
  Call wait_until_closed
  Call folders
  ReadRegStr $6 HKCU "${OLD_ENTRY}" "InstallLocation"
  ${If} $6 != ""
  ${AndIf} ${FileExists} "$6\.usertrace-app"
    StrCpy $4 "$6"
    StrCpy $5 "usertrace"
    Call wait_until_closed
  ${Else}
    StrCpy $6 ""
  ${EndIf}
  !insertmacro RemoveProgram "$INSTDIR" "osintpeek" ; the files of an older version must not mix with these
  ClearErrors
  SetOutPath "$INSTDIR"
  File /r "${TREE}\*.*"
  ${If} ${Errors}
    MessageBox MB_ICONSTOP "$(BROKEN)" /SD IDOK
    SetErrorLevel 4
    Abort
  ${EndIf}
  SetOutPath "$LOCALAPPDATA\$LISTS\sites.d"
  SetOverwrite ifnewer ; the program may have fetched later ones
  File "${SITES}\*.json"
  SetOverwrite on
  WriteUninstaller "$INSTDIR\uninstall.exe"
  ${If} $6 != ""
    !insertmacro RemoveProgram "$6" "usertrace"
    Delete "$6\uninstall.exe"
    RMDir "$6"
    Delete "$SMPROGRAMS\usertrace.lnk"
    Delete "$DESKTOP\usertrace.lnk"
    DeleteRegKey HKCU "${OLD_ENTRY}"
    DeleteRegKey HKCU "Software\Classes\AppUserModelId\usertrace"
    ; What was started by its full path, such as an AI program, goes on working through a link.
    CopyFiles /SILENT "$INSTDIR\osintpeek.exe" "$INSTDIR\usertrace.exe"
    CopyFiles /SILENT "$INSTDIR\bin\osintpeek.cmd" "$INSTDIR\bin\usertrace.cmd"
    ${IfNot} ${FileExists} "$6"
      nsExec::Exec '"$SYSDIR\cmd.exe" /c mklink /J "$6" "$INSTDIR"'
      Pop $0
      WriteRegStr HKCU "${ENTRY}" "EarlierFolder" "$6"
    ${EndIf}
    SetOutPath "$INSTDIR"
  ${EndIf}
  SetOutPath "$PROFILE\$FOLDER"
  CreateShortcut "$SMPROGRAMS\OsintPeek.lnk" "$INSTDIR\osintpeek.exe" "" "$INSTDIR\osintpeek.ico"
  WriteRegStr HKCU "${NOTIFIER}" "DisplayName" "OsintPeek"
  WriteRegStr HKCU "${NOTIFIER}" "IconUri" "$INSTDIR\osintpeek.ico"
  WriteRegStr HKCU "${ENTRY}" "DisplayName" "OsintPeek"
  WriteRegStr HKCU "${ENTRY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${ENTRY}" "Publisher" "OsintPeek"
  WriteRegStr HKCU "${ENTRY}" "DisplayIcon" "$INSTDIR\osintpeek.ico"
  WriteRegStr HKCU "${ENTRY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${ENTRY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${ENTRY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${ENTRY}" "NoModify" 1
  WriteRegDWORD HKCU "${ENTRY}" "NoRepair" 1
  SectionGetSize ${main} $0
  WriteRegDWORD HKCU "${ENTRY}" "EstimatedSize" $0
SectionEnd

Section "$(DESKTOP)"
  SetOutPath "$PROFILE\$FOLDER"
  CreateShortcut "$DESKTOP\OsintPeek.lnk" "$INSTDIR\osintpeek.exe" "" "$INSTDIR\osintpeek.ico"
SectionEnd

Function un.skip_when_sure
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/sure" $1
  ${IfNot} ${Errors}
    Abort ; the program has asked already
  ${EndIf}
FunctionEnd

Section "Uninstall"
  IfFileExists "$INSTDIR\.osintpeek-app" +3
    SetErrorLevel 5
    Quit
  StrCpy $2 40
  StrCpy $4 "$INSTDIR"
  StrCpy $5 "osintpeek"
  Call un.wait_until_closed
  Call un.folders
  SetOutPath "$TEMP"
  ReadRegStr $6 HKCU "${ENTRY}" "EarlierFolder"
  ${If} $6 != ""
    RMDir "$6" ; only the link
  ${EndIf}
  !insertmacro RemoveProgram "$INSTDIR" "osintpeek"
  Delete "$INSTDIR\usertrace.exe"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR" ; only when it is empty
  Delete "$SMPROGRAMS\OsintPeek.lnk"
  Delete "$DESKTOP\OsintPeek.lnk"
  Delete "$LOCALAPPDATA\$LISTS\sites.d\sherlock.json"
  Delete "$LOCALAPPDATA\$LISTS\sites.d\whatsmyname.json"
  Delete "$LOCALAPPDATA\$LISTS\sites.d\z-maigret.json"
  RMDir "$LOCALAPPDATA\$LISTS\sites.d" ; not when the user has added sites
  Delete "$LOCALAPPDATA\$LISTS\last-start.log"
  RMDir /r "$LOCALAPPDATA\$LISTS\cache" ; what Qt keeps for its window
  RMDir "$LOCALAPPDATA\$LISTS"
  RMDir /r "$LOCALAPPDATA\osintpeek\cache" ; Qt goes by the new name even if the lists are in the old folder
  RMDir "$LOCALAPPDATA\osintpeek"
  RMDir "$PROFILE\$FOLDER"
  DeleteRegKey HKCU "${ENTRY}"
  DeleteRegKey HKCU "${NOTIFIER}"
SectionEnd
