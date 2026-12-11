"""Support ticket helpers: ticket numbering and validated screenshot upload storage."""
import os
import uuid
from PIL import Image
from models import SupportTicket, db, utcnow

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # 5 MiB


def get_support_upload_dir(instance_path: str) -> str:
    path = os.path.join(instance_path, "uploads", "support")
    os.makedirs(path, exist_ok=True)
    return path


def generate_ticket_number() -> str:
    """Generate sequential year-scoped ticket identifier like TKT-2026-0001."""
    year = utcnow().year
    prefix = f"TKT-{year}-"
    existing = (
        db.session.query(SupportTicket.ticket_number)
        .filter(SupportTicket.ticket_number.like(f"{prefix}%"))
        .all()
    )
    max_seq = 0
    for (num,) in existing:
        try:
            seq = int(num.split("-")[-1])
            if seq > max_seq:
                max_seq = seq
        except (ValueError, IndexError):
            continue
    return f"{prefix}{max_seq + 1:04d}"


def validate_and_save_screenshot(file_storage, instance_path: str) -> tuple[str, str]:
    """Validate uploaded screenshot image and persist with a safe UUID filename."""
    if not file_storage or not file_storage.filename:
        raise ValueError("No file provided.")

    original_name = os.path.basename(file_storage.filename).strip()
    _, ext = os.path.splitext(original_name.lower())
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("Unsupported file type. Allowed formats: PNG, JPG, JPEG, GIF, WEBP.")

    file_storage.stream.seek(0, os.SEEK_END)
    size = file_storage.stream.tell()
    file_storage.stream.seek(0)
    if size <= 0:
        raise ValueError("Uploaded file is empty.")
    if size > MAX_ATTACHMENT_BYTES:
        raise ValueError("Screenshot must be 5 MB or smaller.")

    # Verify genuine image payload using Pillow
    try:
        img = Image.open(file_storage.stream)
        img.verify()
    except Exception:
        raise ValueError("Invalid or corrupted image file.")
    finally:
        file_storage.stream.seek(0)

    safe_filename = f"{uuid.uuid4().hex}{ext}"
    upload_dir = get_support_upload_dir(instance_path)
    dest = os.path.join(upload_dir, safe_filename)
    file_storage.save(dest)
    return safe_filename, original_name[:200]
