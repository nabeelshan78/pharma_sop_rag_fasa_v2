# backend/src/api/routes_auth.py
# Authentication (login, first-login password change, password reset, e-signature check, logout) and user management endpoints.
# Moved unchanged from backend/main.py (original lines 331-966).
# The import block below gives this module the names it used from the rest of main.py.

from src.api.core import (
    BaseModel, Depends, ForceResetRequest, GmpSignatureRequest, HTTPException, LoginRequest,
    Request, ResetPasswordRequest, Token, UserCreate, app, create_access_token,
    create_user, delete_user, get_all_users, get_config, get_current_user, get_user,
    json, log_audit_event, sanitize_and_validate_username, status, validate_password_rules, verify_password,
)

# ---------------------------------------------------------------------------


from datetime import datetime, timedelta

# --- FIRST-LOGIN PASSWORD CHANGE (Super Admin) ---
# The Super Admin (root) is created with a known default password. It must be replaced
# with the user's own password at the first sign-in: until then the login only opens the
# change-password screen and no session is issued. Once changed, it is never forced again.
INITIAL_PASSWORD_CHANGE_REQUIRED = "INITIAL_PASSWORD_CHANGE_REQUIRED"

def _initial_password_change_pending(user) -> bool:
    """
    True if this user is a Super Admin who has not yet replaced the initial password:
    the account is flagged for it (set when root is created), or it still uses the
    default password (e.g. a database restored from an older snapshot).
    """
    if not user or user[2] != "FASA SUPER ADMIN":
        return False
    if len(user) > 8 and user[8] == 1:
        return True
    from src.auth.database import HARDCODED_SUPER_ADMIN_PASSWORD
    try:
        return verify_password(HARDCODED_SUPER_ADMIN_PASSWORD, user[1])
    except Exception:
        return False

def _complete_initial_password_change(request: Request, payload: "ResetPasswordRequest", user):
    """
    Replaces the Super Admin's initial password. The current password must be given
    and is verified here (it is the proof of identity — there is no session yet).
    Clearing the flag (update_password) means later sign-ins are never forced again.
    A locked account stays locked (unlocking is a separate, manual action); while it is
    locked, only the emergency override key is accepted as proof, exactly as at login.
    """
    from src.auth.database import (
        HARDCODED_SUPER_ADMIN_PASSWORD,
        update_password, increment_failed_attempts, update_user_lock_status, reset_failed_attempts
    )
    from src.auth.security import hash_password
    from src.auth.emergency_key import verify_emergency_key

    ip_address = request.client.host if request.client else None
    device_info = request.headers.get("User-Agent")
    is_locked = len(user) > 5 and user[5] == 1

    if payload.new_password == HARDCODED_SUPER_ADMIN_PASSWORD or verify_emergency_key(payload.new_password):
        raise HTTPException(status_code=400, detail="The new password cannot be the default password or the emergency key. Please choose your own password.")

    if is_locked:
        proof_ok = bool(payload.old_password) and verify_emergency_key(payload.old_password)
    else:
        proof_ok = bool(payload.old_password) and verify_password(payload.old_password, user[1])

    if not proof_ok:
        log_audit_event(
            event_category="AUTH",
            event_action="PASSWORD_CHANGE_FAILED",
            user_id=user[0],
            user_role=user[2],
            ip_address=ip_address,
            device_info=device_info,
            details=json.dumps({"reason": "Invalid current password", "context": "First-login password change"})
        )
        if not is_locked:
            # Same brute-force protection as the login form
            increment_failed_attempts(user[0])
            user_updated = get_user(user[0])
            max_failed_logins = int(get_config("max_failed_logins") or 3)
            if user_updated and user_updated[3] >= max_failed_logins:
                update_user_lock_status(user[0], True, f"Blocked due to {max_failed_logins} failed password change attempts.")
                log_audit_event(
                    event_category="SECURITY",
                    event_action="USER_LOCKED_OUT",
                    user_id=user[0],
                    user_role=user[2],
                    ip_address=ip_address,
                    device_info=device_info,
                    details=json.dumps({"reason": "Max failed attempts exceeded during first-login password change"})
                )
        raise HTTPException(status_code=400, detail="Invalid current password")

    update_password(user[0], hash_password(payload.new_password))  # also clears force_password_reset
    if not is_locked:
        reset_failed_attempts(user[0])

    log_audit_event(
        event_category="AUTH",
        event_action="PASSWORD_CHANGED_INITIAL",
        user_id=user[0],
        user_role=user[2],
        ip_address=ip_address,
        device_info=device_info,
        details=json.dumps({
            "reason": "Mandatory first-login change of the default Super Admin password completed",
            "account_locked": is_locked
        })
    )
    # account_locked: the account is still locked; the Super Admin signs in with the
    # emergency key and unlocks it in User Management (Super Admin self-unlock).
    return {"status": "success", "account_locked": is_locked}

# In backend/main.py

@app.post("/auth/login", response_model=Token)
async def login_for_access_token(request: Request, form_data: LoginRequest):
    form_data.username = form_data.username.strip().lower()
    user = get_user(form_data.username)
    is_emergency_override = False
    
    # --- PERMANENT DEACTIVATION CHECK ---
    if user and len(user) > 9 and user[9] == 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account deactivated. Contact an Administrator."
        )

    # --- PERMANENT LOCKOUT CHECK & OVERRIDE ---
    if user and len(user) > 5 and user[5] == 1: # is_locked
        # Check for the Super Admin emergency override key (unique per installation,
        # stored as a hash only — see src/auth/emergency_key.py)
        from src.auth.emergency_key import verify_emergency_key
        if user[2] == "FASA SUPER ADMIN" and verify_emergency_key(form_data.password):
            is_emergency_override = True
            log_audit_event(
                event_category="SECURITY",
                event_action="EMERGENCY_OVERRIDE_USED",
                user_id=form_data.username,
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent"),
                details=json.dumps({"message": "Super Admin logged in using emergency override key. Account remains locked until manually reset."})
            )
            # The override key does not bypass the first-login password change.
            if _initial_password_change_pending(user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"type": INITIAL_PASSWORD_CHANGE_REQUIRED, "username": form_data.username}
                )
        else:
            reason = user[6] if len(user) > 6 and user[6] else "Contact an Administrator."
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Account locked. Reason: {reason}"
            )

    # --- REACTIVE PASSWORD CHANGE CHECKS ---
    if user and user[2] != "FASA SUPER ADMIN":
        force_reset = user[8] if len(user) > 8 else 0
        if force_reset == 1:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"type": "ADMIN_RESET_REQUIRED", "username": form_data.username}
            )

    # --- STANDARD PASSWORD CHECK (Skipped if using valid override key) ---
    if not is_emergency_override:
        if not user or not verify_password(form_data.password, user[1]):
            log_audit_event(
                event_category="AUTH",
                event_action="LOGIN_FAILED",
                user_id=form_data.username,
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent")
            )
            
            if user:
                from src.auth.database import increment_failed_attempts, update_user_lock_status
                increment_failed_attempts(form_data.username)
                user_updated = get_user(form_data.username)
                max_failed_logins = int(get_config("max_failed_logins") or 3)
                
                if user_updated[3] >= max_failed_logins:
                    reason_text = f"Blocked due to {max_failed_logins} failed login attempts."
                    update_user_lock_status(form_data.username, True, reason_text)
                    
                    log_audit_event(
                        event_category="SECURITY",
                        event_action="USER_LOCKED_OUT",
                        user_id=form_data.username,
                        ip_address=request.client.host if request.client else None,
                        device_info=request.headers.get("User-Agent"),
                        details=json.dumps({"reason": "Max failed logins exceeded"})
                    )

            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect username or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # FIRST-LOGIN PASSWORD CHANGE (Super Admin): correct credentials, but the initial
        # password has not been replaced yet -> no session; open the change-password screen.
        if user[2] == "FASA SUPER ADMIN":
            from src.auth.database import HARDCODED_SUPER_ADMIN_PASSWORD, reset_failed_attempts
            flagged = len(user) > 8 and user[8] == 1
            if flagged or form_data.password == HARDCODED_SUPER_ADMIN_PASSWORD:
                reset_failed_attempts(form_data.username)  # the password itself was correct
                log_audit_event(
                    event_category="AUTH",
                    event_action="INITIAL_PASSWORD_CHANGE_REQUIRED",
                    user_id=user[0],
                    user_role=user[2],
                    ip_address=request.client.host if request.client else None,
                    device_info=request.headers.get("User-Agent"),
                    details=json.dumps({"reason": "First sign-in with the initial Super Admin password. No session issued until it is changed."})
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"type": INITIAL_PASSWORD_CHANGE_REQUIRED, "username": form_data.username}
                )

        # Reactive Password Expiration check (TTL) ONLY if password was valid
        if not is_emergency_override and len(user) > 7 and user[7] and user[2] != "FASA SUPER ADMIN":
            password_last_changed_str = user[7]
            try:
                last_changed = datetime.fromisoformat(password_last_changed_str)
            except ValueError:
                last_changed = datetime.utcnow()
            
            expiration_days = int(get_config("password_expiration_days") or 90)
            if (datetime.utcnow() - last_changed).days >= expiration_days:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"type": "PASSWORD_EXPIRED", "username": form_data.username}
                )

    
    from src.auth.database import reset_failed_attempts
    reset_failed_attempts(form_data.username)
    db_timeout = get_config("session_timeout_minutes")
    try:
        token_expires = int(db_timeout)
    except (TypeError, ValueError):
        token_expires = 30 

    access_token_expires = timedelta(minutes=token_expires)
    
    access_token = create_access_token(
        data={"sub": user[0], "role": user[2]},
        expires_delta=access_token_expires
    )

    log_audit_event(
        event_category="AUTH",
        event_action="LOGIN_SUCCESS",
        user_id=user[0],
        user_role=user[2],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )

    return {"access_token": access_token, "token_type": "bearer", "role": user[2], "username": user[0]}

@app.post("/auth/reset-password")
async def reset_password(request: Request, payload: ResetPasswordRequest):
    validate_password_rules(payload.new_password)
    payload.username = (payload.username or "").strip().lower()
    user = get_user(payload.username)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # FIRST-LOGIN PASSWORD CHANGE (Super Admin): verified with the current password,
    # handled separately (see _complete_initial_password_change).
    if _initial_password_change_pending(user):
        return _complete_initial_password_change(request, payload, user)

    if len(user) > 5 and user[5] == 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Account locked. Reason: {user[6] if len(user) > 6 and user[6] else 'Contact an Administrator.'}"
        )

    # =================================================================
    # ADD THIS BLOCK: Prevent reusing the current password
    # =================================================================
    if verify_password(payload.new_password, user[1]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="New password cannot be the same as your current password."
        )
    # =================================================================

    force_reset = user[8] if len(user) > 8 else 0
    from src.auth.database import update_password, increment_failed_attempts, update_user_lock_status
    from src.auth.security import hash_password

    if force_reset == 1:
        new_hashed = hash_password(payload.new_password)
        update_password(payload.username, new_hashed)
        log_audit_event(
            event_category="AUTH",
            event_action="PASSWORD_CHANGED_ADMIN_FORCED",
            user_id=payload.username,
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Admin Forced Password Reset Completed"})
        )
        return {"status": "success"}

    # Expiry TTL check
    password_last_changed_str = user[7] if len(user) > 7 and user[7] else str(datetime.utcnow())
    try:
        last_changed = datetime.fromisoformat(password_last_changed_str)
    except ValueError:
        last_changed = datetime.utcnow()
        
    expiration_days = int(get_config("password_expiration_days") or 90)
    
    if (datetime.utcnow() - last_changed).days >= expiration_days:
        if not payload.old_password or not verify_password(payload.old_password, user[1]):
            # Apply max failed login limits to old_password guess!
            increment_failed_attempts(payload.username)
            user_updated = get_user(payload.username)
            max_failed_logins = int(get_config("max_failed_logins") or 3)
            
            if user_updated[3] >= max_failed_logins:
                reason_text = f"Blocked due to {max_failed_logins} failed old-password reset attempts."
                update_user_lock_status(payload.username, True, reason_text)
                log_audit_event(
                    event_category="SECURITY",
                    event_action="USER_LOCKED_OUT",
                    user_id=payload.username,
                    ip_address=request.client.host if request.client else None,
                    device_info=request.headers.get("User-Agent"),
                    details=json.dumps({"reason": "Max failed logins exceeded during password reset"})
                )
            
            raise HTTPException(status_code=400, detail="Invalid old password")
        
        # Reset failed attempts on success
        from src.auth.database import reset_failed_attempts
        reset_failed_attempts(payload.username)
        
        new_hashed = hash_password(payload.new_password)
        update_password(payload.username, new_hashed)
        log_audit_event(
            event_category="AUTH",
            event_action="PASSWORD_CHANGED_EXPIRED",
            user_id=payload.username,
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Password Expired (TTL) Reset Completed"})
        )
        return {"status": "success"}

    raise HTTPException(status_code=403, detail="No password reset required")

@app.post("/auth/verify-signature")
async def verify_gmp_signature(request: Request, sig: GmpSignatureRequest, current_user: dict = Depends(get_current_user)):
    if sig.username != current_user['username']:
        log_audit_event(
            event_category="AUTH",
            event_action="GMP_SIGNATURE_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Attempted to sign for another user", "target_user": sig.username})
        )
        raise HTTPException(status_code=403, detail="Can only sign for yourself")
    
    user = get_user(sig.username)
    if not user or not verify_password(sig.password, user[1]):
        log_audit_event(
            event_category="AUTH",
            event_action="GMP_SIGNATURE_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Invalid password"})
        )
        raise HTTPException(status_code=400, detail="Invalid signature credentials. Please try again.")
        
    return {"status": "verified"}

@app.post("/auth/logout")
async def logout(request: Request, current_user: dict = Depends(get_current_user)):
    log_audit_event(
        event_category="AUTH",
        event_action="LOGOUT",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )
    return {"status": "logged_out"}

@app.get("/auth/me")
async def read_users_me(current_user: dict = Depends(get_current_user)):
    return current_user

# ================= USER MANAGEMENT =================

@app.get("/users")
async def list_users(current_user: dict = Depends(get_current_user)):
    if "users:manage" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    users = get_all_users()
    # Super Admin accounts (root) are visible only to a Super Admin. Other administrators
    # do not see them in User Management (they could not act on them anyway).
    if current_user['role'] != 'FASA SUPER ADMIN':
        users = [u for u in users if u[1] != 'FASA SUPER ADMIN']
    return [{"username": u[0], "role": u[1], "created_at": u[2], "created_by": u[3], "is_locked": bool(u[4]) if len(u) > 4 else False, "is_active": bool(u[5]) if len(u) > 5 else True} for u in users]

class UserLockStatusUpdate(BaseModel):
    is_locked: bool
    justification: str

class UserActivationStatusUpdate(BaseModel):
    is_active: bool
    justification: str

@app.patch("/users/{username}/activation")
async def change_user_activation_status(username: str, update: UserActivationStatusUpdate, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if "users:manage" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    
    if username == "root":
        raise HTTPException(400, "Cannot deactivate root")
    
    if current_user['username'] == username:
        raise HTTPException(400, "Users cannot change their own activation status")
        
    from src.auth.database import get_user, update_user_activation_status
    target_user = get_user(username)
    if not target_user:
        raise HTTPException(404, "User not found")
        
    old_active = "Active" if (len(target_user) > 9 and target_user[9] == 1) else "Deactivated"
    new_active = "Active" if update.is_active else "Deactivated"

    update_user_activation_status(username, update.is_active)
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_ACTIVATION_CHANGED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        previous_value=old_active,
        new_value=new_active,
        justification=update.justification,
        details=json.dumps({"target_user": username})
    )
    return {"status": "updated", "is_active": update.is_active}

@app.patch("/users/{username}/status")
async def change_user_lock_status(username: str, update: UserLockStatusUpdate, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if current_user['role'] not in ['FASA SUPER ADMIN', 'Admin']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": f"User Lock Status for {username}"})
        )
        raise HTTPException(403, "Access Denied")
    
    from src.auth.database import get_user, update_user_lock_status
    target_user = get_user(username)

    # SUPER ADMIN SELF-UNLOCK: a locked Super Admin can only get in with the emergency
    # override key, and nobody else can unlock a Super Admin. So a Super Admin may UNLOCK
    # their own account (e-signed + justified, audited). Locking oneself, and any self
    # change by other roles, stays forbidden.
    is_self_unlock = (
        current_user['username'] == username
        and current_user['role'] == 'FASA SUPER ADMIN'
        and not update.is_locked
        and target_user is not None
        and len(target_user) > 5 and target_user[5] == 1
    )
    if current_user['username'] == username and not is_self_unlock:
        raise HTTPException(400, "Users cannot change their own lock status")

    if not target_user:
        raise HTTPException(404, "User not found")

    if target_user[2] == 'FASA SUPER ADMIN' and current_user['role'] != 'FASA SUPER ADMIN':
        raise HTTPException(403, "System Protection: Only a FASA SUPER ADMIN can modify another Super Admin's lock status.")
        
    old_locked = "Locked" if (len(target_user) > 5 and target_user[5] == 1) else "Active"
    new_locked = "Locked" if update.is_locked else "Active"

    reason = update.justification if update.is_locked else None
    update_user_lock_status(username, update.is_locked, reason)
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_LOCK_STATUS_CHANGED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        previous_value=old_locked,
        new_value=new_locked,
        justification=update.justification,
        details=json.dumps({"target_user": username, "self_unlock": True} if is_self_unlock else {"target_user": username})
    )
    return {"status": "updated", "is_locked": update.is_locked}

@app.patch("/users/{username}/force-reset")
async def force_user_reset(username: str, update: ForceResetRequest, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if current_user['role'] not in ['FASA SUPER ADMIN', 'Admin']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": f"Force Reset for {username}"})
        )
        raise HTTPException(403, "Access Denied")
    
    if current_user['username'] == username:
        raise HTTPException(400, "Users cannot force reset their own password")
    
    from src.auth.database import get_user, flag_user_for_reset
    target_user = get_user(username)
    if not target_user:
        raise HTTPException(404, "User not found")
        
    if target_user[2] == 'FASA SUPER ADMIN':
        raise HTTPException(403, "Super Admin accounts cannot be forced to reset passwords.")
        
    flag_user_for_reset(username)
    
    log_audit_event(
        event_category="SECURITY",
        event_action="USER_FLAGGED_FOR_PASSWORD_RESET",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        justification=update.justification,
        details=json.dumps({"target_user": username})
    )
    return {"status": "flagged"}

@app.post("/users")
async def add_user(request: Request, user: UserCreate, current_user: dict = Depends(get_current_user)):
    user.username = sanitize_and_validate_username(user.username)
    validate_password_rules(user.password)
    if "users:manage" not in current_user['grants']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "User Management"})
        )
        raise HTTPException(403, "Access Denied")
    success = create_user(user.username, user.password, user.role, current_user['username'])
    if not success:
        log_audit_event(
            event_category="USER_MANAGEMENT",
            event_action="USER_CREATION_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "User already exists", "target_user": user.username})
        )
        raise HTTPException(400, "User already exists")
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_CREATED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        new_value=f"Username: {user.username}, Role: {user.role}",
        justification=user.justification
    )
    
    return {"status": "created"}

@app.delete("/users/{username}")
async def remove_user(username: str, justification: str, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if "users:manage" not in current_user['grants']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "User Management"})
        )
        raise HTTPException(403, "Access Denied")

    if current_user['username'] == username:
        raise HTTPException(400, "Users cannot delete their own accounts")
        
    if current_user['role'] == 'Admin':
        from src.auth.database import get_config
        admin_can_delete = get_config("admin_can_delete_users")
        if admin_can_delete != "true":
            raise HTTPException(403, "Admin deletion rights revoked")
            
    if username == "root":
        log_audit_event(
            event_category="USER_MANAGEMENT",
            event_action="USER_DELETION_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Attempted to delete root user"})
        )
        raise HTTPException(400, "Cannot delete root")
    delete_user(username)
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_DELETED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        previous_value=username,
        justification=justification
    )
    
    return {"status": "deleted"}

