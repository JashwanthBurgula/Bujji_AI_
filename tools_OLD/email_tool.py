"""
Email management tool.
"""
import imaplib
import smtplib
import email
from email.message import EmailMessage
from email.header import decode_header
from typing import Dict, Any, List
import os
from loguru import logger

class EmailTool:
    """Tool for sending and receiving emails."""
    
    def __init__(self):
        self.email = os.environ.get("EMAIL_ADDRESS")
        self.password = os.environ.get("EMAIL_PASSWORD")
        self.smtp_server = os.environ.get("SMTP_SERVER", "smtp.gmail.com")
        self.imap_server = os.environ.get("IMAP_SERVER", "imap.gmail.com")
        self.smtp_port = 587
        self.imap_port = 993

    def setup(self, email_addr: str, password: str, smtp_server: str = 'smtp.gmail.com', imap_server: str = 'imap.gmail.com') -> Dict[str, Any]:
        """Configure email settings."""
        self.email = email_addr
        self.password = password
        self.smtp_server = smtp_server
        self.imap_server = imap_server
        
        # Test connection
        try:
            # Test SMTP
            server = smtplib.SMTP(self.smtp_server, self.smtp_port)
            server.starttls()
            server.login(self.email, self.password)
            server.quit()
            
            return {"success": True, "result": True, "message": "Email credentials verified and saved"}
        except Exception as e:
            logger.error(f"Email setup failed: {e}")
            return {"success": False, "result": None, "message": f"Failed to verify credentials: {e}"}

    def _decode_header_value(self, header) -> str:
        """Decode email headers."""
        if not header:
            return ""
        decoded, encoding = decode_header(header)[0]
        if isinstance(decoded, bytes):
            return decoded.decode(encoding or 'utf-8', errors='replace')
        return str(decoded)

    def read_inbox(self, limit: int = 10, unread_only: bool = True) -> Dict[str, Any]:
        """Read recent emails."""
        if not self.email or not self.password:
            return {"success": False, "result": None, "message": "Email not configured. Call setup() first."}
            
        try:
            mail = imaplib.IMAP4_SSL(self.imap_server, self.imap_port)
            mail.login(self.email, self.password)
            mail.select("inbox")
            
            search_crit = "UNSEEN" if unread_only else "ALL"
            _, messages = mail.search(None, search_crit)
            
            email_ids = messages[0].split()
            email_ids = email_ids[-limit:] if email_ids else []
            email_ids.reverse() # Newest first
            
            emails = []
            for e_id in email_ids:
                _, msg_data = mail.fetch(e_id, "(RFC822)")
                for response_part in msg_data:
                    if isinstance(response_part, tuple):
                        msg = email.message_from_bytes(response_part[1])
                        
                        subject = self._decode_header_value(msg["Subject"])
                        sender = self._decode_header_value(msg["From"])
                        date = msg["Date"]
                        
                        # Extract body
                        body = ""
                        if msg.is_multipart():
                            for part in msg.walk():
                                if part.get_content_type() == "text/plain":
                                    try:
                                        body = part.get_payload(decode=True).decode()
                                    except:
                                        pass
                        else:
                            try:
                                body = msg.get_payload(decode=True).decode()
                            except:
                                pass
                                
                        emails.append({
                            "subject": subject,
                            "sender": sender,
                            "date": date,
                            "body_preview": body[:200] + "..." if len(body) > 200 else body
                        })
                        
            mail.logout()
            return {"success": True, "result": emails, "message": f"Retrieved {len(emails)} emails"}
        except Exception as e:
            logger.error(f"Error reading inbox: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def send_email(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        """Send an email."""
        if not self.email or not self.password:
            return {"success": False, "result": None, "message": "Email not configured. Call setup() first."}
            
        try:
            msg = EmailMessage()
            msg.set_content(body)
            msg['Subject'] = subject
            msg['From'] = self.email
            msg['To'] = to
            
            server = smtplib.SMTP(self.smtp_server, self.smtp_port)
            server.starttls()
            server.login(self.email, self.password)
            server.send_message(msg)
            server.quit()
            
            return {"success": True, "result": True, "message": f"Email sent to {to}"}
        except Exception as e:
            logger.error(f"Error sending email: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def search_emails(self, query: str) -> Dict[str, Any]:
        """Search emails using IMAP search."""
        if not self.email or not self.password:
            return {"success": False, "result": None, "message": "Email not configured."}
            
        try:
            mail = imaplib.IMAP4_SSL(self.imap_server, self.imap_port)
            mail.login(self.email, self.password)
            mail.select("inbox")
            
            # Simple SUBJECT or BODY search
            _, messages = mail.search(None, f'OR SUBJECT "{query}" BODY "{query}"')
            email_ids = messages[0].split()
            
            result_count = len(email_ids)
            mail.logout()
            
            return {"success": True, "result": result_count, "message": f"Found {result_count} emails matching '{query}'"}
        except Exception as e:
            logger.error(f"Error searching emails: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_email_summary(self) -> Dict[str, Any]:
        """Get a summary of unread emails."""
        res = self.read_inbox(limit=5, unread_only=True)
        if not res["success"]:
            return res
            
        emails = res["result"]
        if not emails:
            return {"success": True, "result": "You have no unread emails.", "message": "Summary generated"}
            
        summary = f"You have unread emails. Here are the top {len(emails)}:\n\n"
        for i, em in enumerate(emails, 1):
            summary += f"{i}. From: {em['sender']}\n   Subject: {em['subject']}\n"
            
        return {"success": True, "result": summary, "message": "Summary generated"}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute an email action."""
        actions = {
            "setup": self.setup,
            "read_inbox": self.read_inbox,
            "send_email": self.send_email,
            "search_emails": self.search_emails,
            "get_email_summary": self.get_email_summary
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
