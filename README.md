# Verified Telegram Live Chat Bot

## Owner account
The configured owner Telegram numeric ID is **8726267646**. You can override it with the `OWNER_ID` environment variable.

## Features
- Private-channel verification using a Join Request invite link created by the bot.
- Bot automatically approves join requests for configured channels.
- Users return to the bot and press **Verify membership**; actual channel membership is checked.
- Customizable verification-screen text from Admin Panel.
- Customizable welcome message from Admin Panel. Use `{first_name}` to insert the user's first name.
- Any user message (text, photo, video, voice, document, sticker, etc.) is delivered to every admin.
- Admin replies by using Telegram's Reply action on the forwarded user message.
- Admin panel includes channel add/remove/list, broadcast, add admin, statistics, verification text editor, and welcome-message editor.
- SQLite database stores admins, users, channels, settings, and reply-routing.

## Setup
1. Create a Telegram bot with `@BotFather`; copy its bot token.
2. Add the bot to your **private channel as an administrator**.
3. Give the bot permission to **Invite Users / Manage Invite Links**. It also needs to be able to receive join-request updates and check member status. Do not remove its admin rights.
4. Install Python 3.10+ and dependencies:
   ```bash
   pip install -r requirements.txt
   ```
5. Set environment variables:
   - `BOT_TOKEN` = your BotFather token
   - `OWNER_ID` = `8726267646` (already the default in this build; optional unless you want to override)
   - `DB_PATH` = `livechat.sqlite3` (optional)
6. Run:
   ```bash
   python bot.py
   ```
7. Open the bot from the owner account and send `/start`, then `/panel`.

## Add your private channel
1. In Admin Panel, tap **Verification Channel** > **Add channel**.
2. Send the private channel's numeric Chat ID (normally starts with `-100`).
3. The bot checks its admin status and creates an invite link with `creates_join_request=True`.
4. Users tap **Request to Join**. The bot automatically approves requests to configured channels.
5. Users return to the bot and tap **Verify membership**.

The bot must have invite-user/manage-invite-link permission. If Telegram rejects the permission or the channel ID is wrong, the channel will not be added. For privacy, only add the bot to channels you control.

## Change the two messages
- `/panel` > **Verification Text**: send the new text shown above the channel buttons.
- `/panel` > **Welcome Message**: send the new welcome text after successful verification.
- Use `{first_name}` in the welcome text to personalize the greeting.
- `/cancel` cancels an unfinished admin-panel action.

## Admin workflow
- Reply directly to a forwarded user message in the admin chat; your reply is copied to that user.
- **Broadcast** sends the next message to all users who have previously started the bot.
- **Add Admin** is available only to the owner. The new admin must open the bot and press `/start` once.
- Other admins can reply, manage verification channels, and broadcast. Add only trusted people.

## Free hosting and reliability
The source code and libraries are free. A free hosting provider may sleep, stop background workers, or have temporary storage; free 24/7 hosting is not guaranteed. Since this bot uses SQLite, use persistent storage for `livechat.sqlite3`. If the database file is lost, saved users, admins, channels, message settings, and reply mappings are lost. Keep the bot process running continuously.

## Security
- Never share or publish your BotFather token.
- Do not put the real token in a public Git repository.
- Keep the owner account secure. Only the owner can add admins.
- Auto-approval applies to join requests for channels configured in this bot.
