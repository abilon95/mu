#!/usr/bin/env python3
"""
Advanced Confession Bot with SQLite
Features: Comments (Instant), Likes/Dislikes (Live Update), Pagination, Report System, and Live Channel Updates.
Comments are ranked by net likes.
"""

import sqlite3
import logging
import math
from typing import Optional

from telegram import (
    Update,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

# ---------------- CONFIG ----------------
BOT_TOKEN = "8555802437:AAGa2jxe3xkunmjKGJaVh2mwCgn8IrAiTHc"
ADMIN_GROUP_ID = -1003318153703  # Admin Review Group (Still used for Confessions)
TARGET_CHANNEL_ID = -1003351240864 # Public Channel
DB_FILE = "bot_database.db"
# ----------------------------------------

# Logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Conversation States
ACCEPT_TERMS, CHOOSE_TYPE, COLLECT_CONTENT = range(3)

# ---------------- DATABASE MANAGER ----------------
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    # Table for Confessions
    c.execute('''CREATE TABLE IF NOT EXISTS confessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        original_text TEXT,
        channel_message_id INTEGER DEFAULT 0
    )''')

    # Table for Comments
    c.execute('''CREATE TABLE IF NOT EXISTS comments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        confession_id INTEGER,
        user_name TEXT,
        user_id INTEGER,
        text TEXT,
        likes INTEGER DEFAULT 0,
        dislikes INTEGER DEFAULT 0,
        FOREIGN KEY(confession_id) REFERENCES confessions(id)
    )''')

    # Table for Reports
    c.execute('''CREATE TABLE IF NOT EXISTS reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        comment_id INTEGER,
        reporting_user_id INTEGER,
        reason TEXT,
        status TEXT DEFAULT 'pending', -- 'pending', 'resolved', 'dismissed'
        FOREIGN KEY(comment_id) REFERENCES comments(id)
    )''')
    
    conn.commit()
    conn.close()

def db_add_confession(text: str) -> int:
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO confessions (original_text) VALUES (?)", (text,))
    cid = c.lastrowid
    conn.commit()
    conn.close()
    return cid

def db_get_confession_content(conf_id: int) -> Optional[str]:
    """Fetches the original text of a confession."""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT original_text FROM confessions WHERE id = ?", (conf_id,))
    res = c.fetchone()
    conn.close()
    return res[0] if res else None

def db_get_comment_details(comment_id: int) -> Optional[tuple[str, int]]:
    """
    Fetches comment text and the parent confession ID.
    Returns (text, confession_id) or None.
    """
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT text, confession_id FROM comments WHERE id = ?", (comment_id,))
    res = c.fetchone()
    conn.close()
    return res if res else None


def db_update_channel_msg_id(conf_id: int, msg_id: int):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("UPDATE confessions SET channel_message_id = ? WHERE id = ?", (msg_id, conf_id))
    conn.commit()
    conn.close()

def db_get_channel_msg_id(conf_id: int) -> int:
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT channel_message_id FROM confessions WHERE id = ?", (conf_id,))
    res = c.fetchone()
    conn.close()
    return res[0] if res else 0

def db_add_comment(conf_id: int, user_id: int, user_name: str, text: str):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO comments (confession_id, user_id, user_name, text) VALUES (?, ?, ?, ?)",
              (conf_id, user_id, user_name, text))
    conn.commit()
    conn.close()

def db_get_comments(conf_id: int, page: int = 1, per_page: int = 3):
    """
    Fetches comments for a confession, ordered by net likes (likes - dislikes).
    """
    offset = (page - 1) * per_page
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    # Get comments, ordered by (likes - dislikes) DESC (Highest net score first)
    c.execute(
        "SELECT id, user_name, text, likes, dislikes FROM comments WHERE confession_id = ? ORDER BY (likes - dislikes) DESC LIMIT ? OFFSET ?", 
        (conf_id, per_page, offset)
    )
    rows = c.fetchall()
    
    # Get total count (ordering doesn't affect the count)
    c.execute("SELECT COUNT(*) FROM comments WHERE confession_id = ?", (conf_id,))
    total = c.fetchone()[0]
    conn.close()
    return rows, total

def db_get_comment_count(conf_id: int) -> int:
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM comments WHERE confession_id = ?", (conf_id,))
    res = c.fetchone()
    conn.close()
    return res[0] if res else 0

def db_vote_comment(comment_id: int, vote_type: str):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    if vote_type == "up":
        c.execute("UPDATE comments SET likes = likes + 1 WHERE id = ?", (comment_id,))
    else:
        c.execute("UPDATE comments SET dislikes = dislikes + 1 WHERE id = ?", (comment_id,))
    conn.commit()
    conn.close()

def db_get_single_comment_votes(comment_id: int) -> tuple[int, int]:
    """Fetches the latest likes and dislikes count for a single comment."""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT likes, dislikes FROM comments WHERE id = ?", (comment_id,))
    res = c.fetchone()
    conn.close()
    return res if res else (0, 0)

def db_add_report(comment_id: int, user_id: int, reason: str):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    # Check if user already reported this comment
    c.execute("SELECT id FROM reports WHERE comment_id = ? AND reporting_user_id = ?", (comment_id, user_id))
    if c.fetchone():
        conn.close()
        return False # Report already exists
        
    c.execute("INSERT INTO reports (comment_id, reporting_user_id, reason) VALUES (?, ?, ?)",
              (comment_id, user_id, reason))
    conn.commit()
    conn.close()
    return True # Report succeeded

def db_delete_comment(comment_id: int, confession_id: int):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    # Delete the comment
    c.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
    # Mark reports for this comment as resolved
    c.execute("UPDATE reports SET status = 'resolved' WHERE comment_id = ?", (comment_id,))
    conn.commit()
    conn.close()


# ---------------- UTILS ----------------
async def get_bot_username(context):
    me = await context.bot.get_me()
    return me.username

def build_channel_markup(bot_username: str, conf_id: int, count: int):
    # Requirements: "View/Add Comments (n)"
    url = f"https://t.me/{bot_username}?start=conf_{conf_id}"
    text = f"💬 View/Add Comments ({count})"
    return InlineKeyboardMarkup([[InlineKeyboardButton(text, url=url)]])

# ---------------- HANDLERS ----------------

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text_parts = update.message.text.split(maxsplit=1)
    payload = text_parts[1] if len(text_parts) > 1 else None

    # CASE A: User clicked a deep link from channel (e.g., start=conf_55)
    if payload and payload.startswith("conf_"):
        try:
            conf_id = int(payload.split("_")[1])
            context.user_data["active_conf_id"] = conf_id
            
            # Fetch confession content
            conf_text = db_get_confession_content(conf_id)
            if not conf_text:
                await update.message.reply_text("Confession not found.")
                return ConversationHandler.END
            
            # Show the "Hub"
            total_comments = db_get_comment_count(conf_id)
            
            keyboard = [
                [InlineKeyboardButton("➕ Add Comment", callback_data=f"add_c_{conf_id}")],
                [InlineKeyboardButton(f"📂 Browse Comments ({total_comments})", callback_data=f"browse_{conf_id}_1")]
            ]
            
            # Display full confession content and the report hint
            menu_text = (
                f"**Confession #{conf_id}**\n\n"
                f"_{conf_text}_\n\n"
                f"You can always 🚩 report inappropriate comments.\n\n" 
                f"Select an option below:"
            )
            
            await update.message.reply_text(
                menu_text,
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return ConversationHandler.END
        except ValueError:
            await update.message.reply_text("Invalid link.")
            return ConversationHandler.END

    # CASE B: Normal /start -> Submit new confession
    context.user_data["active_conf_id"] = None # Reset
    
    keyboard = [
        [InlineKeyboardButton("✅ Accept Terms", callback_data="accept_terms")],
        [InlineKeyboardButton("❌ Decline", callback_data="decline_terms")]
    ]
    terms_text = (
        "📜 *Terms & Conditions*\n\n"
        "1. Admins will review your message.\n"
        "2. Admins see your identity during review.\n"
        "3. Approved messages are posted anonymously.\n"
        "Click *Accept* to continue."
    )
    await update.message.reply_text(terms_text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown") 
    return ACCEPT_TERMS

# --- Conversation Flow ---

async def accept_terms_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "decline_terms":
        await query.edit_message_text("❌ You declined.")
        return ConversationHandler.END

    # Ask Type
    keyboard = [
        [InlineKeyboardButton("💬 Experience", callback_data="type_exp")],
        [InlineKeyboardButton("💭 Thought", callback_data="type_tht")]
    ]
    await query.edit_message_text("What are you sharing?", reply_markup=InlineKeyboardMarkup(keyboard))
    return CHOOSE_TYPE

async def choose_type_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data["type"] = query.data
    await query.edit_message_text("✔ Okay — send your text now.")
    return COLLECT_CONTENT

async def collect_content_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.message.from_user
    text = update.message.text
    
    parent_id = context.user_data.get("active_conf_id") 
    
    if parent_id is None:
        # === NEW CONFESSION (Requires admin review) ===
        review_msg = (
            f"🛂 *Review New Confession*\n"
            f"👤 Author: {user.full_name} (ID: {user.id})\n"
            f"📝 Content:\n{text}\n\n"
            "Admins: Edit this message to sanitize, then Approve."
        )

        keyboard = [[
            InlineKeyboardButton("✅ Approve", callback_data="admin_approve"),
            InlineKeyboardButton("❌ Reject", callback_data="admin_reject")
        ]]

        sent_msg = await context.bot.send_message(
            chat_id=ADMIN_GROUP_ID, 
            text=review_msg, 
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

        # Store metadata context for the callback
        context.bot_data[f"review_{sent_msg.chat.id}_{sent_msg.message_id}"] = {
            "user_id": user.id,
            "user_name": user.first_name,
            "parent_id": None,
            "original_text": text
        }

        await update.message.reply_text("✅ Confession sent for review!")
        
    else:
        # === NEW COMMENT (Instant publishing) ===
        db_add_comment(parent_id, user.id, user.first_name, text)
        
        # Update the Button on the Original Channel Post
        bot_username = await get_bot_username(context)
        chan_msg_id = db_get_channel_msg_id(parent_id)
        new_count = db_get_comment_count(parent_id)
        
        if chan_msg_id:
            try:
                new_kb = build_channel_markup(bot_username, parent_id, new_count)
                await context.bot.edit_message_reply_markup(
                    chat_id=TARGET_CHANNEL_ID,
                    message_id=chan_msg_id,
                    reply_markup=new_kb
                )
            except Exception as e:
                logger.error(f"Failed to update channel button: {e}")
        
        await update.message.reply_text(f"✅ Your comment on Confession #{parent_id} is live!")
        
    return ConversationHandler.END

# --- Callback Helper Handler (Hub, Browse, Vote, Report) ---

async def general_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    
    # 1. ADD COMMENT BUTTON (from Hub)
    if data.startswith("add_c_"):
        conf_id = int(data.split("_")[2])
        context.user_data["active_conf_id"] = conf_id
        await query.answer()
        await query.message.reply_text("📝 Please type your comment now:")
        return COLLECT_CONTENT

    # 2. BROWSE COMMENTS (Pagination)
    if data.startswith("browse_"):
        # Format: browse_{conf_id}_{page}
        _, conf_id, page = data.split("_")
        conf_id = int(conf_id)
        page = int(page)
        
        comments, total_count = db_get_comments(conf_id, page, per_page=3)
        
        try:
            await query.message.delete()
        except:
            pass

        if not comments:
            await query.message.reply_text("No comments yet.", quote=False)
            return

        # 2b. Print Comments
        for c_id, u_name, c_text, likes, dislikes in comments:
            txt = (
                f"💬 {c_text}\n"
                f"👤 *{u_name}*" 
            )
            
            # Vote Buttons + Report Flag 
            kb = [[
                InlineKeyboardButton(f"👍 {likes}", callback_data=f"vote_{c_id}_up_{conf_id}_{page}"),
                InlineKeyboardButton(f"👎 {dislikes}", callback_data=f"vote_{c_id}_dw_{conf_id}_{page}"),
                InlineKeyboardButton("🚩", callback_data=f"report_{c_id}_{conf_id}") 
            ]]
            
            await query.message.reply_text(
                txt, 
                parse_mode="Markdown", 
                reply_markup=InlineKeyboardMarkup(kb),
                quote=False
            )

        # 2c. Pagination Controls
        total_pages = math.ceil(total_count / 3)
        
        nav_row = []
        if page > 1:
            nav_row.append(InlineKeyboardButton("⬅ Prev", callback_data=f"browse_{conf_id}_{page-1}"))
        
        nav_row.append(InlineKeyboardButton(f"Page {page}/{total_pages}", callback_data="noop"))
        
        if page < total_pages:
            nav_row.append(InlineKeyboardButton("Next ➡", callback_data=f"browse_{conf_id}_{page+1}"))
            
        control_kb = [
            nav_row,
            [InlineKeyboardButton("➕ Add Comment", callback_data=f"add_c_{conf_id}")]
        ]
        
        await query.message.reply_text(
            f"Displaying page {page}/{total_pages}. Total {total_count} Comments",
            reply_markup=InlineKeyboardMarkup(control_kb)
        )
        await query.answer()

    # 3. VOTING (Updates button live)
    if data.startswith("vote_"):
        # Format: vote_{comment_id}_{type}_{conf_id}_{page}
        parts = data.split("_")
        c_id = int(parts[1])
        v_type = parts[2]
        conf_id = parts[3]
        page = parts[4]
        
        # 3a. Update DB
        db_vote_comment(c_id, v_type)
        
        # 3b. Fetch NEW counts
        new_likes, new_dislikes = db_get_single_comment_votes(c_id)
        
        # 3c. Rebuild the keyboard with NEW counts and Report button
        new_kb = [[
            InlineKeyboardButton(f"👍 {new_likes}", callback_data=f"vote_{c_id}_up_{conf_id}_{page}"),
            InlineKeyboardButton(f"👎 {new_dislikes}", callback_data=f"vote_{c_id}_dw_{conf_id}_{page}"),
            InlineKeyboardButton("🚩", callback_data=f"report_{c_id}_{conf_id}") 
        ]]
        
        # 3d. Edit the message to show the updated keyboard
        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(new_kb))

        await query.answer("Vote recorded!")

    # 4. REPORTING (Step 1: Show Reasons)
    if data.startswith("report_"):
        # Format: report_{comment_id}_{conf_id}
        parts = data.split("_")
        c_id = int(parts[1])
        conf_id = int(parts[2])
        
        context.user_data['report_c_id'] = c_id
        context.user_data['report_conf_id'] = conf_id
        
        reasons = [
            "Violence", "Racism", "Sexual Harassment", 
            "Hate Speech", "Spam/Scam", "I don't like it"
        ]
        
        keyboard = [
            [InlineKeyboardButton(r, callback_data=f"reason_{r.replace(' ', '')}") for r in reasons[i:i+2]]
            for i in range(0, len(reasons), 2)
        ]
        keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="noop")])
        
        await query.answer()
        await query.message.reply_text(
            "🚨 **What is wrong with this comment?** (Your report is anonymous)",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown"
        )
        return
        
    # 5. REPORTING (Step 2: Reason Selected)
    if data.startswith("reason_"):
        reason_raw = data.split("_", 1)[1]
        reason = reason_raw.replace(' ', ' ')
        user_id = query.from_user.id
        c_id = context.user_data.get('report_c_id')
        conf_id = context.user_data.get('report_conf_id')
        
        if c_id is None:
            await query.answer("Error: Comment ID lost.")
            return

        success = db_add_report(c_id, user_id, reason)
        
        if success:
            # NEW: Fetch comment details to include in the report
            comment_details = db_get_comment_details(c_id)
            if comment_details:
                reported_text, conf_id_from_db = comment_details
            else:
                reported_text = "[Error: Comment not found in DB]"
                conf_id_from_db = conf_id # Use context ID as fallback

            # Forward report to admin group
            await context.bot.send_message(
                chat_id=ADMIN_GROUP_ID,
                text=f"🚨 **NEW REPORT** on Comment ID **#{c_id}** (Confession #{conf_id_from_db}).\n\n"
                     f"**Reason:** `{reason.title()}`\n\n"
                     f"**📝 Reported Comment Content:**\n"
                     f"> {reported_text}\n\n"
                     f"**Action:**",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("🗑️ Delete Comment", callback_data=f"admin_del_c_{c_id}_{conf_id_from_db}"),
                    InlineKeyboardButton("✅ Dismiss Report", callback_data=f"admin_dis_r_{c_id}")
                ]]),
                parse_mode="Markdown"
            )
            await query.edit_message_text(f"✅ Report submitted successfully for reason: **{reason.title()}**.")
        else:
            await query.edit_message_text("🚫 You have already reported this comment.")
        
        context.user_data.pop('report_c_id', None)
        context.user_data.pop('report_conf_id', None)
        await query.answer()
        return

    if data == "noop":
        await query.answer()

# --- Admin Handler ---

async def admin_review_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    
    # === Handle Report Actions (Delete/Dismiss) ===
    if data.startswith("admin_del_c_"):
        # Format: admin_del_c_{comment_id}_{conf_id}
        parts = data.split("_")
        
        # Correct unpacking logic
        c_id = int(parts[3])
        conf_id = int(parts[4])

        # 1. Delete from DB
        db_delete_comment(c_id, conf_id)
        
        # 2. Update Channel Button Count
        bot_username = await get_bot_username(context)
        chan_msg_id = db_get_channel_msg_id(conf_id)
        new_count = db_get_comment_count(conf_id)

        if chan_msg_id:
            try:
                new_kb = build_channel_markup(bot_username, conf_id, new_count)
                await context.bot.edit_message_reply_markup(
                    chat_id=TARGET_CHANNEL_ID,
                    message_id=chan_msg_id,
                    reply_markup=new_kb
                )
            except Exception as e:
                logger.error(f"Failed to update channel button after deletion: {e}")
        
        await query.edit_message_text(f"🗑️ Comment ID **#{c_id}** deleted. Channel count updated.")
        return

    if data.startswith("admin_dis_r_"):
        # Format: admin_dis_r_{comment_id}
        parts = data.split("_")
        
        # Correct unpacking logic
        c_id = int(parts[3])
        
        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("UPDATE reports SET status = 'dismissed' WHERE comment_id = ? AND status = 'pending'", (c_id,))
        conn.commit()
        conn.close()
        
        await query.edit_message_text(f"✅ Reports for Comment ID **#{c_id}** dismissed.")
        return

    # === Handle New Confession Approval/Rejection ===
    key = f"review_{query.message.chat.id}_{query.message.message_id}"
    meta = context.bot_data.get(key)
    
    if not meta:
        await query.answer("Data lost (restart?).")
        return

    # Extract edited text from the admin message
    current_text = query.message.text
    if "📝 Content:" in current_text:
        final_text = current_text.split("📝 Content:")[1].split("Admins:")[0].strip()
    else:
        final_text = meta["original_text"]

    if data == "admin_reject":
        await query.edit_message_text(f"❌ Rejected.\n\nOriginal: {final_text}")
        del context.bot_data[key]
        return

    if data == "admin_approve":
        # === NEW CONFESSION ONLY ===
        new_id = db_add_confession(final_text)
        bot_username = await get_bot_username(context)
        
        # Post to Channel
        post_text = f"Confession #{new_id}\n\n{final_text}\n\n#Confession"
        
        # Keyboard with 0 comments
        kb = build_channel_markup(bot_username, new_id, 0)
        
        sent = await context.bot.send_message(TARGET_CHANNEL_ID, post_text, reply_markup=kb)
        
        # Save the message ID so we can edit the button later
        db_update_channel_msg_id(new_id, sent.message_id)
        
        await query.edit_message_text(f"✅ Confession #{new_id} Published.")
            
        del context.bot_data[key]

# ---------------- MAIN ----------------
def main():
    init_db()
    
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    # Conversation for Terms -> Type -> Content
    conv = ConversationHandler(
        entry_points=[
            CommandHandler("start", start_command),
            CallbackQueryHandler(general_callback_handler, pattern="^add_c_") 
        ],
        states={
            ACCEPT_TERMS: [CallbackQueryHandler(accept_terms_handler)],
            CHOOSE_TYPE: [CallbackQueryHandler(choose_type_handler)],
            COLLECT_CONTENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, collect_content_handler)],
        },
        fallbacks=[CommandHandler("start", start_command)],
        per_chat=True
    )

    app.add_handler(conv)
    app.add_handler(CallbackQueryHandler(admin_review_handler, pattern="^admin_"))
    app.add_handler(CallbackQueryHandler(general_callback_handler)) # Catch-all for browse/vote/report

    logger.info("Bot is running...")
    app.run_polling()

if __name__ == "__main__":
    main()