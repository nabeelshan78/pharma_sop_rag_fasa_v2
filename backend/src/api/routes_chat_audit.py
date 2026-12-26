# backend/src/api/routes_chat_audit.py
# Chat, Key Terms search and audit trail (list, CSV/PDF export).
# Moved unchanged from backend/main.py (original lines 1872-2278).
# The import block below gives this module the names it used from the rest of main.py.

import threading
from src.api.core import (
    BaseModel, ChatRequest, Depends, HTTPException, Optional, Paragraph,
    Request, SearchRequest, SimpleDocTemplate, Spacer, StreamingResponse, Table,
    TableStyle, app, check_fast_track, colors, csv, getSampleStyleSheet,
    get_config, get_current_user, hashlib, io, json, landscape,
    letter, log_audit_event, rag_engine_ref, require_system_online,
)
from src.api.routes_auth import (
    datetime, timedelta,
)

# ---------------------------------------------------------------------------

# ================= CHAT =================

active_chat_queries = 0
chat_queue_lock = threading.Lock()

@app.post("/chat")
def chat(
    request: ChatRequest,
    current_user: dict = Depends(get_current_user),
    _lock: None = Depends(require_system_online),
):
    if not rag_engine_ref["engine"]:
        raise HTTPException(503, "Neural Engine not ready")

    global active_chat_queries
    
    max_queue_size = int(get_config("max_chat_queue_size") or 5)
    
    with chat_queue_lock:
        if active_chat_queries >= max_queue_size:
            raise HTTPException(503, "Server Busy")
        active_chat_queries += 1

    try:
        # [FAST-TRACK] Intercept conversational queries to bypass RAG
        fast_response = check_fast_track(request.message)
        if fast_response:
            return fast_response
        # [END FAST-TRACK]
        return rag_engine_ref["engine"].query(request.message, rewrite_query=request.rewrite_query, target_language=request.target_language)
    except Exception as e:
        raise HTTPException(500, str(e))
    finally:
        with chat_queue_lock:
            active_chat_queries -= 1

@app.post("/search")
def search_term(
    request: SearchRequest,
    current_user: dict = Depends(get_current_user),
    _lock: None = Depends(require_system_online),
):
    if not rag_engine_ref["engine"]:
        raise HTTPException(503, "Neural Engine not ready")
    try:
        results = rag_engine_ref["engine"].search(request.query)
        return results
    except Exception as e:
        raise HTTPException(500, str(e))

class ExportAuditRequest(BaseModel):
    export_type: str # "ACTIVE_SOPS", "INGESTION_BATCH"
    format: str # "EXCEL", "CSV"
    details: dict = {}

@app.post("/audit/log-export")
async def log_export_action(request: Request, payload: ExportAuditRequest, current_user: dict = Depends(get_current_user)):
    log_audit_event(
        event_category="AUDIT_ACCESS",
        event_action="METADATA_EXPORTED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        details=json.dumps({
            "export_type": payload.export_type,
            "format": payload.format,
            **payload.details
        })
    )
    return {"status": "logged"}

# ================= AUDIT TRAIL =================

# ---------------------------------------------------------------------------
# Audit trail time handling
# ---------------------------------------------------------------------------
# Audit records keep their stored UTC timestamp (it is part of the tamper-evident
# hash chain). Filters and exports only CONVERT: the browser sends UTC bounds and
# its own time zone, and the exports show each record in that local time as well.

def _audit_utc_bound(value: Optional[str]) -> Optional[str]:
    """Normalises a date filter bound to the stored format (UTC ISO-8601, +00:00).
    A bound without a zone is taken as UTC (previous behavior). Unparseable values are
    passed through unchanged."""
    if not value:
        return value
    from datetime import timezone as _tz
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz.utc)
    return dt.astimezone(_tz.utc).isoformat(timespec="microseconds")


def _audit_viewer_timezone(tz_name: Optional[str], tz_offset: Optional[str]):
    """The viewer's time zone for exports: the IANA zone (correct for every date,
    including daylight saving), else the browser's current UTC offset, else UTC.
    Returns (tzinfo, label)."""
    from datetime import timezone as _tz
    if tz_name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(tz_name), tz_name
        except Exception:
            pass
    if tz_offset is not None:
        try:
            minutes = int(tz_offset)
            if abs(minutes) <= 14 * 60:
                sign = "+" if minutes >= 0 else "-"
                label = f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
                return _tz(timedelta(minutes=minutes)), label
        except (TypeError, ValueError):
            pass
    return _tz.utc, "UTC"


def _audit_local_time(timestamp_utc, tzinfo) -> str:
    """'YYYY-MM-DD HH:MM:SS UTC+01:00' in the viewer's time zone."""
    from datetime import timezone as _tz
    try:
        dt = datetime.fromisoformat(str(timestamp_utc).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_tz.utc)
        local = dt.astimezone(tzinfo)
        offset = local.utcoffset() or timedelta(0)
        minutes = int(offset.total_seconds() // 60)
        sign = "+" if minutes >= 0 else "-"
        return f"{local.strftime('%Y-%m-%d %H:%M:%S')} UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    except Exception:
        return str(timestamp_utc or "")[:19]


@app.get("/audit/logs")
async def get_audit_logs(
    request: Request,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user_id: Optional[str] = None,
    event_category: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['FASA SUPER ADMIN', 'QA Operator', 'Admin']:
        raise HTTPException(403, "Access Denied")
    user_name = current_user['username']
    
    from src.auth.database import get_connection
    conn = get_connection()
    c = conn.cursor()
    query = "SELECT * FROM audit_logs WHERE 1=1"
    params = []
    
    if date_from:
        query += " AND timestamp_utc >= ?"
        params.append(_audit_utc_bound(date_from))
    if date_to:
        query += " AND timestamp_utc <= ?"
        params.append(_audit_utc_bound(date_to))
    if user_id:
        query += " AND user_id LIKE ?"
        params.append(f"%{user_id}%")
    if event_category:
        query += " AND event_category = ?"
        params.append(event_category)
        
    query += " ORDER BY timestamp_utc DESC"
    
    c.execute(query, params)
    columns = [desc[0] for desc in c.description]
    logs = []
    for row in c.fetchall():
        log_dict = dict(zip(columns, row))
        if log_dict.get('details'):
            try:
                parsed = json.loads(log_dict['details'])
                if isinstance(parsed, str):
                    try:
                        parsed = json.loads(parsed)
                    except:
                        pass
                log_dict['details'] = parsed
            except:
                pass
        logs.append(log_dict)
    conn.close()
    
    return logs

@app.get("/audit/export/csv")
async def export_audit_csv(
    request: Request,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user_id: Optional[str] = None,
    event_category: Optional[str] = None,
    tz: Optional[str] = None,
    tz_offset: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['FASA SUPER ADMIN', 'QA Operator', 'Admin']:
        raise HTTPException(403, "Access Denied")
        
    log_audit_event(
        event_category="AUDIT_ACCESS",
        event_action="EXPORT_CSV",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )
    
    from src.auth.database import get_connection
    conn = get_connection()
    c = conn.cursor()
    query = "SELECT * FROM audit_logs WHERE 1=1"
    params = []
    
    if date_from:
        query += " AND timestamp_utc >= ?"
        params.append(_audit_utc_bound(date_from))
    if date_to:
        query += " AND timestamp_utc <= ?"
        params.append(_audit_utc_bound(date_to))
    if user_id:
        query += " AND user_id LIKE ?"
        params.append(f"%{user_id}%")
    if event_category:
        query += " AND event_category = ?"
        params.append(event_category)
        
    query += " ORDER BY timestamp_utc ASC"
    c.execute(query, params)
    columns = [desc[0] for desc in c.description]
    rows = c.fetchall()
    conn.close()
    
    # Every record keeps its stored UTC timestamp (column "timestamp_utc", part of the
    # record hash); a "timestamp_local" column next to it shows the viewer's local time.
    viewer_tz, viewer_tz_label = _audit_viewer_timezone(tz, tz_offset)
    ts_index = columns.index("timestamp_utc") if "timestamp_utc" in columns else None

    output = io.StringIO()
    writer = csv.writer(output)
    if ts_index is None:
        writer.writerow(columns)
        for row in rows:
            writer.writerow(row)
    else:
        writer.writerow(columns[:ts_index + 1] + ["timestamp_local"] + columns[ts_index + 1:])
        for row in rows:
            row = list(row)
            writer.writerow(row[:ts_index + 1] + [_audit_local_time(row[ts_index], viewer_tz)] + row[ts_index + 1:])

    writer.writerow([])
    writer.writerow(["--- EXPORT METADATA ---"])
    writer.writerow(["Time Zone:", f"timestamp_local = {viewer_tz_label}; timestamp_utc = stored record time (UTC)"])

    filters_applied = []
    if date_from: filters_applied.append(f"Date From (UTC): {_audit_utc_bound(date_from)}")
    if date_to: filters_applied.append(f"Date To (UTC): {_audit_utc_bound(date_to)}")
    if user_id: filters_applied.append(f"User ID: {user_id}")
    if event_category: filters_applied.append(f"Category: {event_category}")

    if not filters_applied:
        writer.writerow(["Filters Applied:", "None (Full Export)"])
    else:
        writer.writerow(["Filters Applied:"])
        for f in filters_applied:
            writer.writerow(["", f])

    output.seek(0)
    
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit_trail.csv"}
    )

@app.get("/audit/export/pdf")
async def export_audit_pdf(
    request: Request, 
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user_id: Optional[str] = None,
    event_category: Optional[str] = None,
    tz: Optional[str] = None,
    tz_offset: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['FASA SUPER ADMIN', 'QA Operator', 'Admin']:
        raise HTTPException(403, "Access Denied")

    log_audit_event(
        event_category="AUDIT_ACCESS",
        event_action="EXPORT_PDF",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )
    
    from src.auth.database import get_connection
    conn = get_connection()
    c = conn.cursor()
    query = "SELECT timestamp_utc, user_id, user_role, event_category, event_action, justification, record_hash FROM audit_logs WHERE 1=1"
    params = []
    
    if date_from:
        query += " AND timestamp_utc >= ?"
        params.append(_audit_utc_bound(date_from))
    if date_to:
        query += " AND timestamp_utc <= ?"
        params.append(_audit_utc_bound(date_to))
    if user_id:
        query += " AND user_id LIKE ?"
        params.append(f"%{user_id}%")
    if event_category:
        query += " AND event_category = ?"
        params.append(event_category)
        
    query += " ORDER BY timestamp_utc ASC"
    c.execute(query, params)
    rows = c.fetchall()
    conn.close()
    
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(letter))
    elements = []
    
    styles = getSampleStyleSheet()
    normal_style = styles['Normal']
    normal_style.wordWrap = 'CJK'
    
    elements.append(Paragraph("FASA Regulatory Audit Trail", styles['Title']))
    elements.append(Spacer(1, 12))
    
    # Timestamps in the viewer's local time (stored records stay in UTC).
    viewer_tz, viewer_tz_label = _audit_viewer_timezone(tz, tz_offset)
    # Paragraph() parses markup, so stored text must be escaped ("<" or "&" in a
    # justification would otherwise break the export).
    from xml.sax.saxutils import escape as _xml_escape

    def _cell(value):
        return Paragraph(_xml_escape(str(value)), normal_style)

    data = [["Timestamp (Local)", "User ID", "Role", "Category", "Action", "Justification", "Record Hash"]]
    for row in rows:
        data.append([
            _cell(_audit_local_time(row[0], viewer_tz)),
            _cell(row[1] or "SYSTEM"),
            _cell(row[2] or ""),
            _cell(row[3] or ""),
            _cell(row[4] or ""),
            _cell(row[5] or ""),
            _cell(row[6][:12] + "..." if row[6] else "")
        ])
        
    t = Table(data, colWidths=[100, 80, 80, 100, 140, 150, 70])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.grey),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'LEFT'),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('BOTTOMPADDING', (0,0), (-1,0), 12),
        ('BACKGROUND', (0,1), (-1,-1), colors.beige),
        ('GRID', (0,0), (-1,-1), 1, colors.black),
    ]))
    elements.append(t)
    
    filters_applied = []
    if date_from: filters_applied.append(f"Date From (UTC): {_audit_utc_bound(date_from)}")
    if date_to: filters_applied.append(f"Date To (UTC): {_audit_utc_bound(date_to)}")
    if user_id: filters_applied.append(f"User ID: {user_id}")
    if event_category: filters_applied.append(f"Category: {event_category}")

    metadata_html = (
        f"<b>Time Zone:</b> timestamps shown in local time ({_xml_escape(viewer_tz_label)}); "
        "records are stored in UTC.<br/><br/>"
        "<b>Export Parameters &amp; Filters Applied:</b><br/>"
    )
    if not filters_applied:
        metadata_html += "None (Full Export)"
    else:
        metadata_html += "<br/>".join([f"• {_xml_escape(f)}" for f in filters_applied])
        
    elements.append(Spacer(1, 24))
    elements.append(Paragraph(metadata_html, styles['Normal']))
    
    report_text = json.dumps(rows, default=str)
    report_hash = hashlib.sha256(report_text.encode('utf-8')).hexdigest()
    
    elements.append(Spacer(1, 24))
    elements.append(Paragraph(f"<b>Cryptographic Integrity Seal (SHA-256):</b><br/>{report_hash}", styles['Normal']))
    
    doc.build(elements)
    buffer.seek(0)
    
    return StreamingResponse(
        buffer, 
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=audit_trail.pdf"}
    )


# ================= AUDIT TRAIL INTEGRITY CHECK =================

@app.post("/audit/verify-chain")
def verify_audit_chain_endpoint(request: Request, current_user: dict = Depends(get_current_user)):
    """
    Read-only check of the whole audit trail hash chain (same check as
    `python -m src.audit.verify_chain`). The check itself is recorded in the audit trail.
    """
    if current_user['role'] not in ['FASA SUPER ADMIN', 'QA Operator', 'Admin']:
        raise HTTPException(403, "Access Denied")

    from src.audit.verify_chain import verify_audit_chain
    try:
        result = verify_audit_chain()
    except Exception as e:
        print(f"[ERROR] Audit chain check failed: {e}")
        raise HTTPException(500, "The audit trail could not be read for the integrity check.")

    log_audit_event(
        event_category="AUDIT_ACCESS",
        event_action="AUDIT_CHAIN_VERIFIED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        details={
            "result": "INTACT" if result["intact"] else "BROKEN",
            "complete": result["complete"],
            "records_checked": result["total_records"],
            "broken_links": result["broken_links"],
            "first_broken_id": result["first_broken_id"],
            "last_record_id": result["last_record_id"],
            "expected_last_record_id": result["expected_last_record_id"],
            "completeness_failed": [ch["check"] for ch in result["completeness_checks"] if not ch["passed"]],
        },
    )
    return result
