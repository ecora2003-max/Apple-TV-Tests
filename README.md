# Apple-TV-Tests

Die Laufzeitprüfung verwendet einen frischen Google-TV-Emulator mit API 34. Die signierten Versionen W17, W18 und W19 haben denselben Paketnamen und Versionscode (7.0.0/1614). Die [feste Zuordnung](tools/fixtures.py) unterscheidet sie anhand ihres SHA-256, ihrer Größe und des vollständigen öffentlichen Quellcommits. Die verifizierte Identität wird auch am installierten Paket geprüft.

## Start

Eine autorisierte Änderung an `drive-probe-request.txt` auf `main` löst den Dispatcher aus. Dieser startet ausschließlich `.github/workflows/drive-tv.yml` über `workflow_dispatch`. Die erste Markerzeile `fixture=W17`, `fixture=W18` oder `fixture=W19` bestimmt die geprüfte Version. Im manuellen Workflow auf `main` ist dieselbe Auswahl als feste Liste verfügbar. Es läuft höchstens ein Emulator gleichzeitig.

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

## W18-Laufnachweis

Der [erste W18-Lauf](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46337515094) bestätigte den signierten Download, KVM-Gast, ARMv7-JNI, Neuinstallation, installierten Bytehash und Leanback-Start. Der Kaltstartprozess blieb aktiv. Die sieben zeitlich zugeordneten Diagnosemarken enthielten kein Crash-/ANR-Signal. Die Aufnahme lieferte 114 Frames über 15,532 Sekunden bei einer maximalen Bildlücke von 4,032 Sekunden. Die erste UI-Hierarchie war lesbar, die zweite vor der Fokusprüfung fehlte. Es wurden keine Richtungstasten gesendet, die Navigationsabnahme bleibt offen.

## Richtungsprüfung ab W19

Eine lesbare frische Starthierarchie dient zur ersten Orientierung. Eine durchgehend aktive, rein lesende native Testinstrumentation prüft anschließend vor jeder eventuellen Richtungstaste dreimal den vollständigen aktuellen Baum (höchstens 256 Knoten), Fenstereigentümer, sicherheitsrelevante Steuerelemente und die Identität des tatsächlich fokussierten Android-Knotens. Nur ein bestätigter Down-Schritt mit einem stabilen, veränderten Ziel erlaubt die Prüfung eines Up-Gegenschritts. Die App-Aktionen Bestätigen, Zurück, Einwilligen, Anmelden und Kaufen gehören nicht zu diesem Ablauf.

Ab W19 gelten für den Fokusnachweis die nativen Vor-/Nachbefunde und Gerätezeitintervalle. Die älteren Felder `first_candidate_*_changed` und `first_current_changed` werden mit nur einer XML-Starthierarchie nicht mehr gemessen. Beobachtete anonyme Richtungsbewegungen allein erfüllen keinen fachlichen Routentest.

Der [W19-Lauf](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46338921251) bestand die 19 vorgeschalteten JVM-Fälle und acht Python-Testgruppen sowie Transfer, Neuinstallation, KVM-/ARMv7-Prüfung und Kaltstart. 218 Bilder in 12,654 Sekunden, größte Bildlücke 1,700 Sekunden. Die kontinuierliche native Prüfung erreichte den Baum und sperrte aufgrund eines sensiblen oder veränderbaren Steuerelements vor Down. Es wurde keine Richtungstaste gesendet. W19 konnte die betroffene Einzelrolle aus diesem Ergebnis nicht bestimmen.

## Separate Upgrade-Prüfung

Der Workflow-Modus `upgrade` verwendet den geprüften W19-Harness und ausschließlich das private Versionspaar TV.7/1621 und U19/1622. Im Dispatcher wird er durch die erste Zeile `upgrade=TV7-U19` angefordert. Für beide signierten APKs sind eigener Dateiname, Größe, Hash, Version, gemeinsamer Signer und Shared-UID festgelegt. Die Laufzeitprüfung installiert TV.7 auf einem frischen Emulator und ersetzt es mit genau einem `adb install --no-streaming -r`. Eine abgewiesene Aktualisierung wird nicht durch eine Neuinstallation ersetzt.

Für das erfolgreich ersetzte Paket werden die tatsächlich installierten Bytes, der Versionswechsel, Android-Benutzer, Paket-UID, Erstinstallationszeit, fortgeschrittene Aktualisierungszeit und sofern verfügbar der CE-Datenverzeichnis-Inode verglichen. Beide Versionen haben eigene Leanback- und Prozessprüfungen. Die fachliche Persistenz eines Appwerts setzt eine kalibrierte, kontofreie Bedienroute voraus.

Nach abgeschlossener Upgrade- und Startprüfung kann ein optionaler passiver Beobachter auf U19 den Typ und die Fokusbeziehung sensibler Android-Bedienelemente erfassen. Dieser Modus veröffentlicht ausschließlich begrenzte Zahlen und sendet keine Taste. Seine Verfügbarkeit ändert den Paketmanagerbefund nicht.

Der [TV.7→U19-Lauf](https://github.com/ecora2003-max/Apple-TV-Tests/actions/runs/46340253419) bestand auf Google TV API 34. Die Paketverwaltung akzeptierte genau einen Ersatz mit `-r`. Beide installierten SHA-256 stimmten mit dem jeweils signierten Eingang überein. Paket-UID, Android-Benutzer, Erstinstallationszeit und CE-Datenverzeichnis-Inode blieben gleich, die Aktualisierungszeit stieg. Beide Leanback-Starts führten in den Vordergrund, beide Prozesse blieben im Beobachtungsfenster stabil und die phasenbezogene Crash-/ANR-Suche war unauffällig. Ein Appwert und ein physischer Philips-TV wurden nicht geprüft.

Auf der aktuellen U19-Oberfläche erkannte das nachgeschaltete passive Survey genau einen aktivierten, fokussierbaren, nicht klickbaren Knoten aus der Gruppe SeekBar/RatingBar mit `ACTION_SET_PROGRESS`. Sein Bezug zum aktuellen Eingabefokus blieb unbekannt. Der Beobachter löste keine Bedienaktion aus. Diese Einzelbeobachtung betrifft U19 nach dem Update.

`upgrade=U21-U22` prüft denselben Paketmanager-Vertrag separat an den signierten Testkandidaten U21/1623 und U22/1624. Der Lauf verifiziert beide installierten Dateien sowie Benutzer, UID, Installationszeiten und CE-Inode, soweit der Paketmanager ihn meldet. Er startet jede Version einmal und sendet keine Taste.

## Visuelle Richtungsprüfung

Der gesonderte Modus `calibrate` lädt genau eine signierte und gepinnte W19-, U19- oder U21-APK. Der Dispatcher akzeptiert `calibrate=W19`, `calibrate=U19` und `calibrate=U21`. Auf einer frisch gestarteten App prüft der Modus höchstens vier kurze Richtungen in der Reihenfolge Down, Up, Right, Left. Vor jeder Taste müssen dasselbe aktive Android-Appfenster und ein dreimal eindeutig bestätigter gewöhnlicher Eingabefokus vorliegen. Aktive Regler und ähnliche Widgets sperren die Taste, wenn sie im fokussierten Zweig liegen. Ein davon unabhängiger Regler ist kein Eingabeempfänger. Bei Texteingabe, Web-Inhalten und unklarem Fenster endet die Richtungsprüfung. Das Protokoll sendet ausschließlich Richtungstasten.

Die Aufnahme mit 1×-Animationen bleibt im flüchtigen Runner. Zu einem bestätigten Fokuswechsel vergleicht der Runner die echten Bildpixel an beiden nativen Fokuszielen, sofern beide Positionen vor und nach der Eingabe ausreichend stabil und unterscheidbar sind. Er gibt ausschließlich begrenzte aggregierte Werte aus. Zielverschiebung, lokaler Farbunterschied, Änderung der übrigen Bildfläche und größte Bildlücke sind getrennte Messungen. Die Fokusmessung belegt keine bestimmte fachliche Zielreihenfolge, und die Bildabstände allein belegen weder Flüssigkeit noch tatsächliche TV-Latenz.

`calibrate-right=U19` bzw. `calibrate-right=U21` fordert einen frischen, separat geprüften Ein-Emulator-Lauf mit genau einem möglichen Right-Druck aus dem stabilen Anfangsfokus an. Die App-Oberfläche wird anhand fester nativer Vorfahrenmerkmale eingeordnet. Geschützte oder unbekannte Bildinhalte werden nicht veröffentlicht. Nur wenn derselbe Bildinhalt in stabilen Originalauflösungs-Frames vor und nach dem Fokuswechsel eindeutig verfolgt werden kann, wird die gerenderte Skalierung über wiedererkannte Kantenpatches berechnet. Ein Wert von 0 bezeichnet fehlende Messbarkeit.

Der separate Endpunktmodus `calibrate-top` verlangt die eindeutig bestätigte native Vorfahrenkennung `top_nav_tabs`. Die breite obere Navigation ist von den unteren Navigationscontainern getrennt. Bei einem verifizierten Zustand nimmt der Runner je zwei zeitlich gebundene PNG-Bilder vor und nach dem einzelnen Right-Druck auf. Das Bildschirmvideo bleibt aktiv. Die Bilder dienen bei lückenhafter Videobildrate zur statischen Vergleichsmessung und verbleiben privat im flüchtigen Runner.
Beide Bildpaare haben ein eigenes Gerätezeitfenster von 7,5 Sekunden. Erst nach dem Vorher-Paar bestätigt Android den unveränderten nativen Eingabefokus erneut dreimal. Der Runner meldet bei fehlenden Bildern nur feste Kategorien für Zeitfenster, ADB-Aufruf, PNG-Format und Größe.

Der Modus `passive-trace` akzeptiert ausschließlich die separat gepinnte und signierte U21-Diagnosefixture. Er startet keine Tastensimulation. Die Aufnahme enthält nur den passiv beobachteten Kaltstart. Die öffentliche Diagnose enthält ausschließlich feste Toolbar-Ereignisse aus dem nachgewiesenen Kaltstartprozess und Zeitfenster. Die privaten Aufnahmen und Rohprotokolle verbleiben im flüchtigen Runner.

`search-route=U21` verwendet dieselbe Diagnosefixture. Der Lauf beginnt nur bei bestätigtem Menüfokus. Vor jedem Schritt benötigt er zwei valide Bildschirmbilder, drei übereinstimmende native Fokusabfragen und die zum Kaltstartprozess passende Toolbar-Rolle. Bis zu fünf Rechtsdrücke folgen den nachgewiesenen Nachbartabs der Originalleiste. Nur der bestätigte klickbare Such-Tab erhält einen einzelnen Druck auf OK. Bei sichtbaren Genrekacheln können zwei separat abgesicherte Runter-Schritte vom Such-Tab über die Suchleiste zu einer Kachel führen. Der Lauf klickt weder die Suchleiste noch eine Kachel an. Unsichere Zustände beenden den Lauf. Das Emulatorvideo mit 1× Animationen, UI-Hierarchien und Bildschirmbilder verbleiben im Runner. Der öffentliche Bericht enthält ausschließlich feste Rollencodes und aggregierte Prüfergebnisse.

`new-entry=U22` prüft den Einstieg in „Neu“ mit einer getrennt gepinnten Diagnosefixture. Schon vor der ersten Taste muss der sichtbare native Inhalt einen exakt gebundenen, verfügbaren ersten Eintritt melden. Die App bestätigt jeden tatsächlich vorhandenen Nachbartab bis „Neu“. Aus dem dreifach bestätigten nativen Fokus auf „Neu“ sendet der Test genau ein Runter, wenn der gleiche Eintritt noch gültig ist. Das Ergebnis verlangt die vom App-Graph behandelte Inhaltskante, den bestätigten Fokus desselben Regaltitels oder derselben ersten Karte und einen nativ erkannten Fokus außerhalb der Top-Leiste. Der Lauf sendet kein OK. Video und Bildschirmbilder bleiben im Runner.


### Passiver Kaltstart-Fokus auf U24

Der Modus `focus-origin` ist an die signierte Standard-Fixture U24 und den Plan `standard` gebunden. Nach einer ersten Leanback-Initialisierung startet der Runner dieselbe Installation per Force-Stop und Leanback erneut. Der Observer liest den ersten zugänglichen Eingabefokus nach diesem Start. Nach zwei Sekunden prüft er den Fokus zweimal im Abstand von 180 ms. Die zweite Kategorie setzt denselben bestätigten nativen Knoten bei beiden Lesungen voraus.

`initial` und `settled` unterscheiden `tab-host`, `nested-container` und `nested-fragment`. Das Präfix `child-of-` bezeichnet ein fokussiertes Kind des jeweils nächsten Hosts. `wide-top` bezeichnet die bestätigte Region der breiten Hauptleiste, `other` eine andere bekannte Region und `unavailable` einen unbestimmten oder gesperrten Befund. Der Runner prüft die einzelne App-PID und das Vordergrundfenster vor und nach der Messung. Der Observer prüft zusätzlich die Fensterkennung während der Messung. Wechselt das beobachtete Fenster oder der Prozess, verwirft der Runner beide Werte. Eine unbestimmte zweite Messung beendet den Lauf erfolglos.

Der feste Dispatcher-Marker lautet `observe-focus=U24`. Der Reader sendet keine Bedieneingaben. Er gibt ausschließlich die Prüfphase, die gemeinsame Prozess-/Fensterbestätigung und die beiden Kategorien aus. Die Messung beschreibt die native Startregion dieser Version. Im U23-Lauf 46425485655 ließ sich kein vergleichbares Paar bestätigen.

### U23→U24

Der feste Dispatcher-Marker `upgrade=U23-U24` verwendet nur den Standard-Upgrade-Plan. U23 (1625) und U24 (1626) werden separat vor der Installation nach exakter Größe, SHA-256, ursprünglichem V3-Signer, Paket, Version, Leanback, Shared-UID und ARMv7 geprüft. Signiertes U24: 94.515.489 Bytes, SHA-256 `835b61d8003e0a0abf06db85d818fc9e9afb5809c5dea0194b77d6a71bb8c0a2`, App-Quellcommit `0e41d80849bcb874923a031797e072c0bd299ba8`. Genau ein `adb install --no-streaming -r` und installierter Hash vor/nach dem Update; Paketmanager-/Appstart- und Cleanup-Gates. Kein UI-Navigationsnachweis.
