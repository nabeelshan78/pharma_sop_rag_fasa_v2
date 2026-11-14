# src/auth/permissions.py
# File: src/auth/permissions.py Defines the rules. No hardcoded role checks in the UI.


# 1. Define Grants (Capabilities)
GRANTS = {
    "system:root": "Manage critical system settings (LLM, Timeouts)",
    "users:manage": "Create and delete users",
    "sop:upload": "Upload new SOP files via Dashboard",
    "sop:ingest": "Trigger vector indexing",
    "sop:read": "View SOP metadata/list",
    "chat:query": "Interact with the RAG Chat"
}

# 2. Map Roles to Grants
ROLE_DEFINITIONS = {
    "FASA SUPER ADMIN": [
        "system:root", 
        "users:manage", 
        "sop:upload", 
        "sop:ingest", 
        "sop:read", 
        "chat:query"
    ],
    "Admin": [
        "users:manage", 
        "sop:upload", 
        "sop:ingest", 
        "sop:read", 
        "chat:query"
    ],
    "QA Operator": [
        "sop:upload", 
        "sop:ingest", 
        "sop:read", 
        "chat:query"
    ],
    "Operator": [
        "chat:query"
    ]
}

def check_access(user_role: str, required_grant: str) -> bool:
    """
    The Single Source of Truth for security checks.
    """
    if not user_role:
        return False
    
    allowed_grants = ROLE_DEFINITIONS.get(user_role, [])
    return required_grant in allowed_grants

def get_available_roles(current_user_role: str):
    """
    Returns the list of roles the current user is allowed to create.
    """
    if current_user_role == "FASA SUPER ADMIN":
        return ["Admin", "QA Operator", "Operator"]
    elif current_user_role == "Admin":
        return ["QA Operator", "Operator"]
    else:
        return []