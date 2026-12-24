"""The guard and permission-list endpoints use the same active membership rules."""

PROJECT_PERMISSIONS = """
    SELECT p.name FROM project_memberships m
    JOIN project_role_permissions rp ON rp.role_id = m.role_id
    JOIN permissions p ON p.id = rp.permission_id
    WHERE m.user_id = $1 AND m.project_id = $2 AND m.status = 'active'
"""

SURVEY_PERMISSIONS = """
    SELECT p.name FROM project_memberships m
    JOIN surveys s ON s.project_id = m.project_id AND s.id = $3
    JOIN permissions p ON p.id IN (
        SELECT permission_id FROM project_role_permissions WHERE role_id = m.role_id
        UNION ALL
        SELECT rp.permission_id FROM survey_membership_roles a
        JOIN survey_role_permissions rp ON rp.role_id = a.role_id
        WHERE a.membership_id = m.id AND a.project_id = m.project_id AND a.survey_id = s.id
    )
    WHERE m.user_id = $1 AND m.project_id = $2 AND m.status = 'active'
"""
