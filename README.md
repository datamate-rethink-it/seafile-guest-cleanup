# seafile-guest-cleanup

Deaktiviert und löscht (optional) Seafile-Gäste, die sich lange nicht angemeldet haben.
Ein einzelnes Python-Skript ohne Abhängigkeiten, das über die Admin-API von Seafile arbeitet.
Gedacht für den nächtlichen Aufruf per [Ofelia](https://github.com/mcuadros/ofelia).

| Bedingung | Aktion |
|---|---|
| Gast ist aktiv und der letzte Login ist älter als `DEACTIVATE_DAYS` (Standard 180) | deaktivieren |
| Gast ist bereits deaktiviert und der letzte Login ist älter als `DELETE_DAYS` | löschen (nur wenn `DELETE_DAYS` angegeben ist) |

- Betroffen sind nur Konten mit der Rolle `guest`.
- Admins (`is_staff`) und Konten mit SSO- oder LDAP-Verknüpfung (`social_auth`) werden nie angefasst. Es geht also nur um lokale Konten mit Benutzername und Passwort.
- Wer sich nie angemeldet hat, wird am Anlagedatum gemessen.
- Es werden **keine Benachrichtigungen** verschickt (siehe unten).

**Standard ist der Probelauf.** Ohne `--apply` zeigt das Skript nur an, was es tun würde, und ändert nichts.

## Voraussetzungen

- **Seafile Pro 13.0.** Rollen gibt es nur in der Pro Edition.
- **Python 3.** Nur die Standardbibliothek. Der Seafile-Container bringt Python 3 bereits mit.
- **Ein API-Token eines System-Admins.** Am besten legt man dafür ein eigenes Admin-Konto an, damit Änderungen im Admin-Log zuzuordnen sind.

Token holen (funktioniert nicht mit aktivierter Zwei-Faktor-Authentifizierung):

```bash
curl -s -d "username=<admin-login>" -d "password=<passwort>" \
  https://seafile.example.com/api2/auth-token/
# {"token": "..."}
```

## Aufruf

```
guest_cleanup.py [--apply] <SEAFILE_URL> <ADMIN_TOKEN> [DEACTIVATE_DAYS] [DELETE_DAYS]
guest_cleanup.py [--apply] <SEAFILE_URL> [DEACTIVATE_DAYS] [DELETE_DAYS]   # Token aus $SEAFILE_ADMIN_TOKEN
```

Beispiele:

```bash
# Probelauf: wer würde nach 6 Monaten deaktiviert, wer nach 8 Monaten gelöscht?
./guest_cleanup.py https://seafile.example.com "$TOKEN" 180 240

# Wirklich deaktivieren, nicht löschen
./guest_cleanup.py --apply https://seafile.example.com "$TOKEN" 180

# Deaktivieren und löschen
./guest_cleanup.py --apply https://seafile.example.com "$TOKEN" 180 240
```

Beispielausgabe:

```
215 Gaeste geprueft (PROBELAUF - nichts wird geaendert, aktiv mit --apply)
12 uebersprungen: 11 SSO/LDAP, 1 Admin
2 Gaeste deaktivieren (> 180 Tage)
  max@auth.local (max@example.org) letzter Login 2026-05-22
  erika@auth.local (erika@example.org) nie eingeloggt, angelegt 2026-04-02
1 deaktivierte Gaeste loeschen (> 240 Tage)
  alt@auth.local (alt@example.org) letzter Login 2026-03-01
```

Die Zeile „uebersprungen“ zählt Gäste, die das Skript grundsätzlich nicht anfasst: Gäste mit SSO- oder LDAP-Verknüpfung (zum Beispiel `saml`) und Gäste mit Admin-Rechten. Findet das Skript nichts zu tun, obwohl alte Gäste vorhanden sind, liegt es meist an dieser Zeile.

Exit-Code `0` heißt alles in Ordnung. `1` bedeutet einen Fehler, zum Beispiel einen falschen Token oder einen fehlgeschlagenen API-Aufruf. Bei einzelnen Fehlern arbeitet das Skript die übrigen Konten trotzdem ab.

## Einbindung mit Ofelia (Seafile 13 Docker)

Ofelia läuft als eigener Container und führt das Skript per `docker exec` im Seafile-Container aus. Die Job-Definition steht als Labels am Seafile-Container. Die fertige Compose-Erweiterung dafür liegt in [`guest-cleanup.yml`](guest-cleanup.yml).

1. **Dateien kopieren**: `guest_cleanup.py` und `guest-cleanup.yml` in das Seafile-Verzeichnis legen, zum Beispiel `/opt/seafile/`.

2. **URL eintragen**: In `guest-cleanup.yml` in der `command`-Zeile `https://seafile.example.com` durch die eigene Adresse ersetzen. Die Tage am Ende nach Bedarf anpassen.

3. **`.env` ergänzen**:
   ```bash
   COMPOSE_FILE='seafile-server.yml,caddy.yml,guest-cleanup.yml'   # guest-cleanup.yml anhängen
   GUEST_CLEANUP_TOKEN=<Admin-API-Token>
   ```
   Der Token landet als Umgebungsvariable im Seafile-Container und taucht so nicht in der Prozessliste oder im Ofelia-Log auf. Mit `docker inspect` ist er weiterhin sichtbar.

4. **Starten**:
   ```bash
   docker compose up -d
   ```

5. **Probelauf prüfen**: Ofelia führt den Job zur eingestellten Zeit aus, standardmäßig täglich um 03:30. Man kann ihn auch sofort von Hand anstoßen:
   ```bash
   docker exec seafile python3 /opt/guest_cleanup.py https://seafile.example.com 180 240
   docker logs ofelia        # Ausgabe der nächtlichen Läufe
   ```

6. **Scharf schalten**: Ist die Liste plausibel, in `guest-cleanup.yml` `--apply` einfügen:
   ```yaml
   ofelia.job-exec.guest-cleanup.command: "python3 /opt/guest_cleanup.py --apply https://seafile.example.com 180"
   ```
   Danach `docker compose up -d` ausführen und **Ofelia neu starten** (`docker restart ofelia`). Ofelia liest die Labels nur beim Start.

Hinweise zu Ofelia:
- Der Zeitplan hat ein **Sekundenfeld**: `"0 30 3 * * *"` bedeutet täglich um 03:30:00.
- Läuft Ofelia schon für andere Jobs, entfällt der `ofelia`-Service in `guest-cleanup.yml`. Der laufende Ofelia muss nach dem Hinzufügen der Labels neu gestartet werden.

## Empfohlene Einführung

1. Den Probelauf mit den gewünschten Werten ausführen und die Liste prüfen.
2. Wochen bis Monate nur **deaktivieren** lassen, also `--apply` ohne `DELETE_DAYS`.
3. **Löschen frühestens nach `DELETE_DAYS − DEACTIVATE_DAYS` Tagen einschalten**, bei 180/240 also nach 60 Tagen.

Der Grund für Schritt 3: Das Skript merkt sich nicht, *wann* es ein Konto deaktiviert hat. Es misst immer am letzten Login. Im laufenden Betrieb liegen deshalb automatisch 60 Tage zwischen Deaktivieren und Löschen. Wird das Löschen aber gleich beim ersten Einsatz eingeschaltet, deaktiviert das Skript Gäste mit mehr als 8 Monaten ohne Login in der ersten Nacht und löscht sie in der zweiten.

## Was Seafile dabei tut

Laut Quellcode von Seahub, Branch `13.0` (`seahub/api2/endpoints/admin/users.py`, `seahub/base/accounts.py`, `seahub/utils/__init__.py`):

**Deaktivieren** (`PUT /api/v2.1/admin/users/<email>/`, `is_active=false`):
- Es wird **keine Mail verschickt**. Seahub verschickt eine Mail nur, wenn ein Konto **aktiviert** wird.
- Die Web- und API-Tokens des Users werden gelöscht, ebenso die API-Tokens seiner eigenen Bibliotheken. Desktop- und Mobile-Clients verlieren damit den Zugang.
- Freigaben und Daten bleiben erhalten. Ein Admin kann das Konto jederzeit wieder aktivieren.

**Löschen** (`DELETE /api/v2.1/admin/users/<email>/`):
- Bibliotheken, **die dem Gast gehören, werden gelöscht**. Normalerweise dürfen Gäste keine eigenen Bibliotheken anlegen. Wenn die Gast-Rolle das bei euch erlaubt, vorher prüfen.
- Freigaben an den Gast werden entfernt.
- Der Vorgang erscheint im Admin-Log (Admin-Operationen) unter dem Admin-Konto, zu dem der Token gehört.

## Hinweise und Grenzen

- **Was "letzter Login" bedeutet**: Synchronisieren zählt nicht. Ein neuer Login mit Passwort in der Mobile-App oder im Desktop-Client zählt dagegen wie ein Web-Login.
- **Wieder aktivierte Gäste**: Aktiviert ein Admin einen Gast von Hand, ändert sich der letzte Login erst bei der nächsten Anmeldung. Bis dahin deaktiviert das Skript den Gast in der nächsten Nacht wieder. Liegt der letzte Login schon jenseits von `DELETE_DAYS`, wird der Gast in der Nacht darauf gelöscht. Beim Aktivieren bekommt der Gast übrigens eine Mail (siehe oben).
- **Von Hand deaktivierte Gäste** werden ebenfalls gelöscht, sobald ihr letzter Login älter als `DELETE_DAYS` ist. Warum ein Konto deaktiviert wurde, prüft das Skript nicht.
- **Eigenheit der Seahub-API**: `GET /api/v2.1/admin/users/` liefert pro Seite `per_page + 1` Einträge, aufeinanderfolgende Seiten überlappen also. Das Skript dedupliziert deshalb nach E-Mail und blättert, bis keine neuen Einträge mehr kommen.
- **Fehlerfall bei Seahub**: Bei einem internen Fehler ignoriert Seahub den Filter `role=guest` und liefert alle User. Das Skript prüft die Rolle deshalb zusätzlich selbst.

## Tests

Die Tests laufen gegen einen Mock der Admin-API, der das Verhalten von Seahub 13.0 nachbildet. Dazu gehören die überlappenden Seiten und der ignorierte Filter.

```bash
python3 -m unittest discover -s tests -v
```

Die Tests ersetzen keinen Probelauf gegen ein echtes System.
