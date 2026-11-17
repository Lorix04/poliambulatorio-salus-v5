# Remediation della copia di pubblicazione

Il 17 novembre 2026 sono state aggiornate le dipendenze nella copia preparata per il nuovo repository privato Salus V5. Il checkout di sviluppo originale e il candidato congelato 8D conservano la propria identità.

## Python

Certifi passa da 2026.7.22 a 2026.10.19 per GHSA-6q48-6c7w-9gw2. Dnspython passa da 2.8.0 a 2.9.2 per GHSA-45c3-73f7-pv4m e GHSA-vvf4-9x63-8xvv. I due pacchetti sono fissati anche in requirements.in. La rigenerazione universale del lock conserva tutte le altre versioni Python. L’installazione pulita è eseguita con Python 3.12.13 e il ruolo applicativo viene verificato su un PostgreSQL QA separato.

## Build CSS

Tailwind rimane nella serie 4.3 e passa alla patch 4.3.5. La prova della CLI aggiornata lasciava picomatch 4.0.7 nella catena di @parcel/watcher. L’advisory GHSA-fc5q-39xc-vjpf non indicava una prima versione corretta pubblicata al momento della verifica.

La compilazione usa ora l’integrazione PostCSS ufficiale, con @tailwindcss/postcss 4.3.5 e postcss 8.5.33. scripts/build_css.mjs mantiene i comandi npm run build:css e npm run watch:css, gli ingressi e gli output esistenti e le opzioni -i e -o. La modalità watch usa il watcher nativo di Node e mantiene l’ultimo output valido quando il CSS contiene errori. Il test automatico verifica discovery delle utility, determinismo, cambiamento di sorgente e ripresa dopo errore. Usare Node 24, come nel profilo CI del progetto.

Il frontend continua a usare il CSS statico compilato e i token Salus. La nuova compilazione mantiene le variabili semantiche e l’ordine effettivo dei layer. Preflight resta escluso. La build precedente inclusa nel checkout aveva un banner Tailwind 4.1.10, mentre package.json dichiarava 4.3.3. La versione del CSS distribuito viene ora riallineata alla toolchain bloccata.

Il lock npm conserva versioni, integrità dei pacchetti e dipendenze opzionali delle piattaforme supportate. Le installazioni di verifica hanno usato npm ci --ignore-scripts. La policy CI della copia include l’audit npm e una ricompilazione con controllo del diff.

## Prove e limiti

I risultati completi di build, audit, PostgreSQL QA e confronti browser sono nel dossier locale di preparazione. I test di sicurezza delle dipendenze e le regressioni applicative hanno gate distinti dalle verifiche operative, CI remota, UAT e produzione.

[Integrazione PostCSS ufficiale](https://tailwindcss.com/docs/installation/using-postcss) · [Advisory Picomatch](https://github.com/advisories/GHSA-fc5q-39xc-vjpf) · [Advisory Certifi](https://github.com/advisories/GHSA-6q48-6c7w-9gw2) · [Advisory DNS](https://github.com/advisories/GHSA-45c3-73f7-pv4m) · [Advisory DNS WKS](https://github.com/advisories/GHSA-vvf4-9x63-8xvv)
