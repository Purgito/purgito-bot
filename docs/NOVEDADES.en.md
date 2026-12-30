# Changelog

**Last updated:** December 30, 2026

A plain-language summary of Purgito's new features, improvements, and
fixes. The full technical detail, for anyone who wants to read it, lives
in the [GitHub repository](https://github.com/Purgito/purgito-bot).

# 2026

## Recent updates

### New
- `dl` and `gif` now work with text before them, including earlier lines: "look at this !dl <link>". They only respond when there is a link, an attachment or a reply to work with.
- Premium takes larger files: `dl` up to 250 MB (what doesn't fit in Discord arrives as a 24-hour link) and `gif` with videos up to 100 MB, images up to 25 MB and a result up to the server's upload limit.
- `/dl` in direct messages and group chats replies in your Discord language (English unless it is Spanish).
- **Learning** section in the Statistics tab: a progress bar toward the 50 messages Purgito needs before it can generate phrases, a breakdown by channel, messages learned per day (separating live messages from history loads), upcoming expirations, and a projection only when there is enough data. It explains which messages don't count and how long they are kept.
- Turning learning on for a channel (from `/settings`, `/setup` or the dashboard) now requires confirming a notice: it explains what Purgito stores, that it keeps it for 30 days at most, that anyone can exclude themselves and request deletion of their data in the Privacy Center, and that you must tell the server's members. Channels that were already learning are unchanged.
- Privacy Center (https://purgito.app/privacidad): anyone can download their data, request its deletion (7 days at most), stop being learned from and imitated on every server, and make other requests about their data. It replaces the `/privacidad`, `/mis_datos` and `/borrar_mis_datos` commands, which are retired.
- `!dl` now also downloads YouTube Shorts (`youtube.com/shorts/...` links). Regular YouTube videos still don't work.
- Visible usage limits per server: learned messages, GIFs, and meme images each have a cap, and the dashboard warns when a server is getting close to it.
- **Phrases** category in `/settings`: add, view, and delete special phrases straight from Discord, without opening the dashboard.
- **YouTube** and **Automatic memes** expanded in `/settings`: you can now add subscriptions and turn on automatic memes right from the Discord panel, not just remove them.
- Button to wipe a server's corpus from `/settings`, with a required confirmation before deleting.
- `/imitar_mezcla`: blends two members' styles into a single generated message.
- Export and import embed templates as a file, to reuse them across servers.
- Scheduled announcements: weekly mode (pick specific weekdays and a fixed time), in addition to interval or daily.
- Live Twitch alerts: same idea as YouTube notifications, with optional role mentions.
- `!dl <link>` / `purgito dl <link>`: downloads a video from Instagram, TikTok, Twitter/X, or Facebook and uploads it to the channel — also works by replying to a message that has the link, no need to repeat it.
- Image-editing commands (`!deepfry`, `!caption`, `!triggered`, `!wasted`, `!wanted`, and more — full list in `/help`): applied to the image you upload, the one you're replying to, or your avatar if there's neither. Work with `!` or `purgito` in front, same as `!dl`.
- `!gif`: converts a video into a GIF -- attached, or an Instagram/TikTok/Twitter-X/Facebook link (your own or from the message you're replying to), same as `!dl`. `!gifcaption`, `!gifspeed`, `!gifreverse`, and `!gifwide` edit a GIF you already have (add text, change speed, reverse it, stretch it).
- Per-server custom text command prefix (it used to be fixed at `!`).
- The dashboard's GIFs tab now shows who sent each GIF, with a view to see just one person's.
- Expanded Stats tab: activity over the last 14 days, who fed the corpus the most, and the most frequent words.
- Manager role (Server tab → General): delegate a Discord role with access to Announcements, Embeds, Phrases, Triggers, Reactions, GIFs, and YouTube/Twitch/RSS, without giving out Administrator or full "Manage Server".
- Export and import the chat's behavior settings (enabled, frequency, and probabilities) as a file, to reuse it on another server.
- A heads-up in the updates channel when a server is getting close to or hits the cap for saved GIFs or special phrases.
- First steps checklist in INICIO: three steps (choosing learning channels, having something learned already, customizing the style) that check themselves off as they're completed, and the checklist hides itself once they're done.
- Public Changelog page (`/en/changelog`, `/es/novedades`): a plain-language summary of what's changed in Purgito — linked from Resources in the site menu.
- Filter to show only already-configured channels in the channel matrix, on top of searching by name.
- Undo when deleting a phrase, trigger, or reaction: a prompt gives you a few seconds to cancel before it's actually deleted.
- `/dl` now also exists as a slash command, installable on your Discord account: usable in a direct message with Purgito or a group DM, without being in a server. `/gif` is also a slash command now, but stays server-only, with the option to upload a video or image directly, on top of a link.

### Improved
- A tidier dashboard: options are grouped into Chat, Automation, Messages and Server. YouTube, Twitch and RSS share **Content alerts**; triggers and reactions share **Automatic replies**; and Welcome, Goodbye and Boosts share **Server events**.
- Every dashboard section now explains how it works, with concrete rules and an animated example.
- Learned messages and each person's writing style are now kept for 30 days at most (previously 180). Anything older than that was deleted. GIFs and the other retention periods are unchanged.
- Memes (`/momo`, `/meme`, automatic memes and the 🎯 reaction) and the Groq integration are retired: Purgito no longer sends messages or images from your server to any external AI service. The Premium limits and perks that depended on memes are removed too.
- Privacy: Purgito's backups are now encrypted and delete themselves; the limit is that none exceeds 14 days. If a backup ever had to be restored, the deletions already requested are applied again before the bot starts. Full details are in the privacy policy.
- Privacy: backups are now made every day (they used to be weekly). If one ever had to be restored, servers that had already been deleted and learning opt-outs are also re-applied.
- Text commands that upload a file (`!dl`, `!gif`, image-editing ones like `!deepfry` or `!caption`, and `purgito generar`) now add “Sent by @user” to the message, so it's clear who requested it even if they delete their command. Slash commands (`/dl`, `/gif`) don't need it: Discord already shows who used them.
- The sidebar scrollbar on the Purgito Guide no longer uses the browser's default color.
- The server switcher in the dashboard no longer looks cramped against the sidebar's edge.
- A single module search in the dashboard: there used to be two doing the same thing, and the sidebar one disappeared when you collapsed it.
- More consistent spacing between title, description, and content within the Stats tab.
- The welcome message no longer mentions memes on non-Premium servers.
- Special phrases and configurable reactions are no longer Premium-only: available on every server.
- When automatic memes can't post (no saved photos, or not enough conversation), Purgito now warns once in the channel instead of silently failing every few minutes.
- CHAT and Channels now warn before you leave if a change is still saving or failed to save, so you don't lose it without noticing.
- The channel matrix (speaks/replies/learns) now shows as readable cards on mobile instead of a cramped table with tiny checkboxes.
- The First steps guide in INICIO can be dismissed even with steps left unfinished, and the step about learning new messages no longer reads like a repeat of choosing channels.
- Fewer redundant dashboard modules: Customization is now edited directly from INICIO (it used to lead to a separate page with the same thing), and Command prefix + Memory cleanup were merged into one module, General. The bot's updates channel setting moved to Automation, alongside YouTube/Twitch/RSS.
- The dashboard's sidebar now starts with its categories collapsed (only the one for the module you're viewing opens), so it no longer has its own scroll separate from the rest of the page.
- `/refeed_channels` now has a 60-second per-server cooldown, so it can't be accidentally relaunched several times in a row.
- HISTORIAL's action filter now has specific options for more change types (user exclusions, command prefix, Twitch, mention channels, updates channel, phrases), instead of lumping them all under "All actions".
- The dashboard now loads faster, especially the first time you open it in a session.
- `!gif` now also turns an image (PNG, JPG, or WEBP) into a GIF, not just a video -- attached, from the message you're replying to, or embedded in another bot's result.
- The image-editing commands (`!deepfry`, `!caption`, `!wide`, `!invert`, and the rest -- full list in `/help`) now also accept a GIF as their source, not just a still image: the effect is applied to every frame and the result comes out animated. `!triggered` still always uses a still image, since it already generates its own short GIF.
- Stats now also shows the quota for Announcements, Embed templates, Phrase packs, and Channel triggers, with the same near-limit/full warning that saved messages, GIFs, and phrases already had.
- The Channels matrix now flags muted (ignored) channels so they don't look identical to an active one.
- Undo when deleting now also covers Announcements, embed templates in Embeds, and "Reset" on Welcome/Goodbye/Boost, same as it already did for phrases, triggers, and reactions.
- Numbers across the dashboard (members, learned messages, GIFs, and the rest of the stats) are now formatted to match the panel's language, instead of always using Spanish number formatting even when viewing it in English.
- The Change history now shows the previous value for single-value settings: command prefix, Manager role, chat parameters (server-wide and per-channel), updates channel, and the bot's style.

### Fixed
- Anyone can now sign in to the Privacy Center with their Discord account to download their data, opt out of learning or request deletion, even if they do not manage any server. Before, only people who managed a server could sign in. The Center is also now listed under the **Resources** menu.
- GIFs saved before the latest storage change that could no longer be opened were removed from the server's collection. If someone shares one of those GIFs again, it is now saved properly instead of ending up with a broken link.
- The dashboard's YouTube module showed an error ("emptyState is not defined") instead of the subscription list.
- Stats showed every text channel as "read" even when only a few were actually enabled to learn from.
- In Automatic reactions, adding an emoji closed the modal (you had to reopen it for each one) and adding several in a row often got blocked for too many requests.
- A channel with a lot of history no longer eats into the learned-message quota of other channels on the same server — the limit is now per channel.
- Same fix for `/imitar`: a very active member no longer displaces another member's saved style.
- Videos flagged as sensitive content by Instagram, TikTok, or Twitter can now only be uploaded with `!dl` in a channel marked NSFW.
- The "Choose which channels it learns from" step in INICIO's First steps guide now correctly unchecks itself if you remove all learning channels — it used to stay marked as done forever.
- Adding a special phrase identical to one that already exists in the same pool is now rejected instead of saving a duplicate.
- A new GIF with a thumbnail similar to another server's no longer gets mistaken for that server's content.
- `!dl` and `!gif` find the video when replying to another bot's message that shows it as a link preview or a file attachment; `!gif` now also finds it when that bot posts the video directly in the embed, with no link or attachment (e.g. another meme bot's result) — it used to ask for a video even when one was right there.
- `!gif` now also works when replying to an Instagram, TikTok, Twitter/X, or Facebook link that Discord showed as a video preview — it used to ask for a video even though the link was right there, because those sites don't let you download the file straight from the preview (`!dl` with the same link already worked).
- `!gif` now also finds the video or GIF when replying to another bot's result, even if that bot builds its message with Discord's newer card-style layout instead of the classic preview box — it used to keep asking for a video even when one was right there.
- `!gifwide`, `!gifspeed`, `!gifreverse`, and `!gifcaption` now find the GIF when replying to a message with one sent from Discord's built-in GIF picker — it used to ask for a GIF even when one was right there, because that GIF doesn't arrive as a file attachment.
- Welcome, goodbye, and boost messages: if Purgito loses permission to post in the chosen channel, or the assigned template gets deleted, the dashboard now flags it in the Events module instead of silently stopping with no indication at all.
- A scheduled announcement that loses permission to post in its channel now gets flagged in the Announcements list, instead of still looking active as if nothing were wrong.
- RSS: if a feed changes URL or stops existing, it's now flagged in the list the same way a deleted or permission-less channel already was.
- Saving the command prefix, the Manager role, a user exclusion, or importing chat settings showed a confusing error message when something failed, instead of explaining what went wrong.
- Role pickers (Manager role, YouTube/Twitch/RSS mention role, Layout V2 role buttons) now flag it when the chosen role gets deleted, instead of looking like nothing was ever picked.
- Removed the Memes entry from the dashboard menu — it didn't show any real functionality.
- `!gifwide`, `!gifspeed`, `!gifreverse`, `!gifcaption`, and the image-editing commands now recognize a GIF even when it's actually a video that looks the same (common with something reposted from Twitter or Reddit) — they used to ask for a GIF, or the image filters would silently use your avatar instead, even though the message showed exactly what a real GIF looks like.
- The image-editing commands now recognize a GIF when replying to a message that forwards it (Discord's "Forward" feature) or one uploaded with an image extension instead of GIF (common when pasting it from the clipboard) — they used to silently use your avatar, or reject the file as an unsupported format, even though the GIF was right there.
- `/help` showed commands with a fixed `!` even when the server had a custom prefix — it now uses the configured symbol.
- `!dl` replied "make sure the post is public and still exists" when the Instagram, TikTok, or Twitter/X link was a photo instead of a video — it now says that post has no video to download.
- Editing a scheduled announcement that already had a saved embed no longer wipes it out when you save other changes (like the channel or the schedule).
- Editing the Welcome, Goodbye, or Boost template when it uses Layout V2 no longer ends in a generic error: it now takes you to edit it from Embeds instead.
- Editing a template with more than one embed from Welcome/Goodbye/Boost no longer silently drops the extra embeds, keeping just the first.
- A Manager editing a classic template from Embeds no longer sees raw untranslated text labels instead of the real text.
- A YouTube subscription with a broken feed (changed URL or no longer exists) is now flagged in the panel, same as it already was for Twitch and RSS.
- The Chat Simulator now shows the real reason it didn't generate a reply (for example, a trigger with no phrases available) and the server's specific error when there is one, instead of always the same generic message.
- A channel trigger pointing to an empty phrase pack now flags it in the dashboard (in the trigger list and while editing it), instead of matching and sending nothing with no clue why.
- The "Dashboard" button in `/help` took you to the homepage instead of your server's dashboard — it now opens the dashboard directly, and if you weren't logged in it asks you to log in and takes you there afterward.
- Images for embeds and Layout V2 files over 1 MB now upload correctly: they used to fail with an error even though the real limit is 8 MB for images and 10 MB for files.
- Text commands (`!`) now reply when something fails or an argument isn't valid; they used to stay silent.
- 30 days after Purgito leaves a server, who sent each GIF, blocked GIFs, the bot's style, and images uploaded from the panel are now deleted too; that data used to stay behind.
- GIFs whose link no longer works no longer hold up the preview of new GIFs.

## Version 1.1.0 — June 28, 2026

### New
- Meme generation with `/momo` and `/meme`, with AI-generated captions.
- Image collection for memes: reacting with 🎯 on a photo saves it as a template.
- Schedulable automatic memes per channel.
- Configurable special phrases, with a low chance of appearing and a minimum time between each.
- Configurable automatic reactions to chat messages.
- YouTube notifications when a channel uploads a new video.
- Chat mode: Purgito replies automatically when mentioned or replied to.
- `/imitar @user`: generates a message imitating a specific member's style.
- Welcome message when the bot is added to a new server.
- `/settings` configuration panel, organized by category.
- `/setup`: step-by-step guide to set up a new server.

## Version 1.0.0 — June 1, 2026

### New
- First public release: per-server GIF collection and text generation from what the bot learns in chat.
