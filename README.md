# Apple-TV-Tests

Die Laufzeitprüfung verwendet einen frischen Google-TV-Emulator mit API 34. Die signierten Versionen W17 und W18 haben denselben Paketnamen und Versionscode (7.0.0/1614). Die [feste Zuordnung](tools/fixtures.py) unterscheidet sie anhand ihres SHA-256, ihrer Größe und des vollständigen öffentlichen Quellcommits. Die verifizierte Identität wird auch am installierten Paket geprüft.

## Start

Eine autorisierte Änderung an `drive-probe-request.txt` auf `main` löst den Dispatcher aus. Dieser startet ausschließlich `.github/workflows/drive-tv.yml` über `workflow_dispatch`. Die erste Markerzeile `fixture=W17` oder `fixture=W18` bestimmt die geprüfte Version. Im manuellen Workflow auf `main` ist dieselbe Auswahl als feste Liste verfügbar. Es läuft höchstens ein Emulator gleichzeitig.

Der bestehende OIDC-Zugang erteilt zeitlich begrenzten Lesezugriff. Der Download verlangt genau einen passenden Dateinamen und die erwartete Größe. Vor der Installation prüft der Runner außerdem SHA-256, Signaturzertifikat, v3-Signatur, Paket und Version, Leanback-Eintrag und ELF-ABI aller 25 Bibliotheken.

## Ergebnisse

Der Job prüft KVM am Gastprozess, den tatsächlichen ARMv7-JNI-Aufruf, die Neuinstallation, die installierten Bytes und den Leanback-Start. Ein zweiter Kaltstart im selben Emulator läuft unter Bildschirmaufnahme mit Animationen auf 1×. Die Navigation verwendet ausschließlich Richtungstasten nach zwei übereinstimmenden Prüfungen einer anwendungseigenen Oberfläche mit fokussierbaren Elementen. Je erreichter Oberfläche kann sie ganz entfallen.

Die numerischen Videobefunde zeigen Bildabstände, sichtbare Bildänderungen und die zeitliche Abdeckung der Eingaben. Eine Bildänderung allein belegt keinen Fokuswechsel. Ein gesetztes Oberflächenmerkmal bezeichnet ein erkanntes Element im UI-Baum. Die formale Abnahme einzelner Navigationskriterien erfordert eigene Sollwerte und bestätigte Ausgangs- und Endzustände.

Der öffentliche Lauf gibt feste Prüfstatus und begrenzte Messwerte aus. APK, Aufnahmen, UI-Hierarchien, Logcat und weitere Rohbelege verbleiben im flüchtigen Runner und werden dort entfernt. Der App-Lauf verwendet ausschließlich den schreibgeschützten Drive-Scope.

## Synthetischer Rückkanal

Der explizite Modus `synthetic-return` startet keinen Emulator. Er ist auch durch den exakten Testmarker `Request: synthetic return slot only` auslösbar. Er sucht mit dem Read-only-Token den eigens freigegebenen synthetischen Slot und verlangt die ursprünglichen Metadaten. Zum Lesen der ursprünglichen Bytes und für das mögliche Überschreiben dieses einen Testmarkers verwendet er separat den engeren Scope `drive.file`. Der öffentliche Quelltext enthält ausschließlich den festen synthetischen Ersatzinhalt.

Im [ersten Rückkanaltest](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46335580201) bestätigte der Read-only-Token die erwarteten Metadaten und Bearbeitungsberechtigung. Der `drive.file`-Token erhielt beim Lesen des ursprünglichen Inhalts HTTP 404. Der Test endete vor dem Schreibaufruf. Ein Rücktransfer von App-Aufnahmen ist weiterhin offen.

## W17-Laufnachweise

- [Neuinstallation und Leanback-Start](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46334513512) mit bestandenem ARMv7-JNI-Test und unauffälliger Crash-/ANR-Suche.
- [Erste echte Kaltstartaufnahme](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46334919790) mit 93 dekodierten Bildern in 9,96 Sekunden. Der Fokus-Guard hielt vor der ersten Richtungstaste an.
- [Guard-Kalibrierung](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46335673320) mit 109 Bildern. Die Kandidatenliste veränderte sich zwischen UI-Abfragen. Es wurde keine Richtungstaste gesendet. Im Diagnosezeitraum erkannte der Harness ein Prozess-Crashsignal, am Ende der Aufnahme lief die App wieder. Der damalige Prüfstand konnte Ursache und Prozessphase nicht zuordnen.
- [W17-Lauf mit sieben Gerätezeitmarken](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46336773429) mit 176 Frames und identischer Kaltstart-PID bis zum Ende. Das vorherige Crashsignal trat in diesem Lauf nicht auf. Die nativen Fokusbedingungen waren nicht erfüllt, daher wurden keine Richtungstasten gesendet.
