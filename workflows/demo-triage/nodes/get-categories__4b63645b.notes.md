The category list is data, not workflow: workflows/demo-triage/categories.json is the copy git keeps, pushed with scripts/sync_table_rows.py.

Return All is on because a Data Table get returns only 50 rows otherwise. Always Output Data is on so an empty table still reaches Build Prompt. The table is found by name, so this node carries no id from any one n8n instance.