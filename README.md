---
title: Mayarin Daily Report Bot
sdk: docker
app_port: 7860
---

# Mayarin Daily Report Bot

Senin-Jumat 17:00 WIB bot mem-ping @Mayarin Team di channel dengan tombol
**Isi Daily Report**. Form (modal) disimpan sebagai baris di Notion.

## Notion database
Buat database dengan properti persis ini:
`Name` (title), `Date` (date), `Author`, `Discord ID`, `Done`, `Blocker`, `Plan` (semua text).
Share database ke integration Notion kamu (Connections).

## Deploy ke Hugging Face Space
1. Buat Space baru, SDK **Docker**, upload isi folder ini.
2. Settings > Secrets: isi semua variabel di `.env.example`.
3. Space gratis akan sleep jika tidak ada traffic. Ping `https://<space>.hf.space/health`
   tiap ~10 menit (mis. UptimeRobot) atau pakai hardware upgrade agar jadwal jam 17:00 tidak terlewat.

## Tes
`/send-daily-report` (needs Manage Server) posts the prompt now; `/weekly-recap` posts the weekly recap; `/clear-chat amount:N` deletes the last N messages (needs Manage Messages).
