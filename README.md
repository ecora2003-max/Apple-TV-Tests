# Apple-TV-Tests

Der W17-Lauf prüft die signierte Apple-Music-TV-Testversion 7.0.0 (1614) auf einem frischen Google-TV-Emulator mit API 34. Die Testlogik verwendet den festgelegten Quellstand `93cd61cf42c8bd8876a6a1a53b473d2b9b13af40` aus [Apple](https://github.com/ecora2003-max/Apple/tree/93cd61cf42c8bd8876a6a1a53b473d2b9b13af40).

## Start

Eine autorisierte Änderung an `drive-probe-request.txt` auf `main` löst den Dispatcher aus. Dieser startet ausschließlich `.github/workflows/drive-tv.yml` über `workflow_dispatch`. Derselbe Workflow kann direkt auf `main` gestartet werden. Es läuft höchstens ein Emulator gleichzeitig.

Der bestehende OIDC-Zugang erteilt zeitlich begrenzten Lesezugriff. Der Download verlangt genau einen passenden Dateinamen und die erwartete Größe. Vor der Installation prüft der Runner außerdem SHA-256, Signaturzertifikat, v3-Signatur, Paket und Version, Leanback-Eintrag und ELF-ABI aller 25 Bibliotheken.

## Ergebnisse

Der Job prüft KVM am Gastprozess, den tatsächlichen ARMv7-JNI-Aufruf, die Neuinstallation, die installierten Bytes und den Leanback-Start. Ein zweiter Kaltstart im selben Emulator läuft unter Bildschirmaufnahme mit Animationen auf 1×. Die Navigation verwendet ausschließlich Richtungstasten nach zwei übereinstimmenden Prüfungen einer anwendungseigenen Oberfläche mit fokussierbaren Elementen. Je erreichter Oberfläche kann sie ganz entfallen.

Die numerischen Videobefunde zeigen Bildabstände, sichtbare Bildänderungen und die zeitliche Abdeckung der Eingaben. Eine Bildänderung allein belegt keinen Fokuswechsel. Ein gesetztes Oberflächenmerkmal bezeichnet ein erkanntes Element im UI-Baum. Die formale Abnahme einzelner Navigationskriterien erfordert eigene Sollwerte und bestätigte Ausgangs- und Endzustände.

Der öffentliche Lauf gibt feste Prüfstatus und begrenzte Messwerte aus. APK, Aufnahmen, UI-Hierarchien, Logcat und weitere Rohbelege verbleiben im flüchtigen Runner und werden dort entfernt. Das Dienstkonto benötigt keine Drive-Schreibrechte.
