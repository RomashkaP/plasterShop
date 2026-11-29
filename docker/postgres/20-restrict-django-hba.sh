#!/usr/bin/env bash

# The official entrypoint can source a non-executable .sh file.
# Keep options, variables and traps inside this subshell.
(
    set -euo pipefail

    hba_token() {
        local value=$1
        if [[ -z "$value" || "$value" == *$'\n'* || "$value" == *$'\r'* ]]; then
            printf '%s\n' 'HBA identifiers must be nonempty and on one line.' >&2
            return 1
        fi

        # PostgreSQL treats a leading slash as regex syntax even inside quotes.
        if [[ "$value" == /* ]]; then
            value=$(printf '%s' "$value" | sed 's/[][\\.^$*+?(){}|]/\\&/g')
            value="/^${value}\$"
        fi
        printf '"%s"' "${value//\"/\"\"}"
    }

    app_db=${POSTGRES_DB:?Set POSTGRES_DB}
    app_role=${PROD_DJANGO_DB_USER:?Set PROD_DJANGO_DB_USER}
    if [[ "$app_role" == "${POSTGRES_USER:?Set POSTGRES_USER}" ]]; then
        printf '%s\n' 'The administrator and Django must use distinct roles.' >&2
        exit 1
    fi

    LC_ALL=C
    if (( ${#app_db} > 63 || ${#app_role} > 63 )); then
        printf '%s\n' 'HBA identifiers exceed the PostgreSQL image identifier limit.' >&2
        exit 1
    fi
    database=$(hba_token "$app_db")
    role=$(hba_token "$app_role")
    hba=${PGDATA:?Set PGDATA}/pg_hba.conf
    begin='# BEGIN plaster_shop Django HBA rules'
    end='# END plaster_shop Django HBA rules'
    staged=$(mktemp "${hba}.XXXXXX")
    trap 'rm -f -- "$staged"' EXIT

    {
        printf '%s\n' "$begin"
        printf 'local %s %s scram-sha-256\n' "$database" "$role"
        printf 'host %s %s all scram-sha-256\n' "$database" "$role"
        printf 'local all,replication %s reject\n' "$role"
        printf 'host all,replication %s all reject\n' "$role"
        printf '%s\n' "$end"
        if IFS= read -r first < "$hba" && [[ "$first" == "$begin" ]]; then
            # Remove only a complete, previously generated block at the top.
            awk -v end="$end" 'NR > 1 && found { print; next } $0 == end { found=1 } END { if (!found) exit 1 }' "$hba"
        else
            cat -- "$hba"
        fi
    } > "$staged"
    mv -- "$staged" "$hba"
)
