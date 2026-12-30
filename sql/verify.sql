-- Run on the dedicated Scout database as the migration owner.
SELECT role_name,
 has_schema_privilege(role_name,'public','CREATE') AS schema_create,
 has_table_privilege(role_name,'public_evidence','SELECT') AS safe_evidence,
 has_table_privilege(role_name,'public_attempt_history','SELECT') AS safe_history,
 has_table_privilege(role_name,'model_attempts','SELECT') AS private_payload,
 has_table_privilege(role_name,'sheet_rows','SELECT') AS sheet_ids,
 has_table_privilege(role_name,'public_membership','SELECT') AS safe_membership,
 has_table_privilege(role_name,'sheet_snapshots','SELECT') AS private_snapshots,
 has_table_privilege(role_name,'collection_archive','SELECT') AS private_archive,
 has_table_privilege(role_name,'provider_health','UPDATE') AS set_cooldown,
 has_table_privilege(role_name,'runs','INSERT') AS start_run,
 has_table_privilege(role_name,'assessments','UPDATE') AS save_result,
 has_table_privilege(role_name,'assessments','DELETE') AS delete_result,
 has_table_privilege(role_name,'model_attempts','DELETE') AS delete_reservation
FROM (VALUES ('scout_web'), ('scout_worker')) AS v(role_name);
