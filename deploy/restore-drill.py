"""Restore the synthetic Compose test database into a fresh, network-isolated PG16 container."""
import json
import secrets
import subprocess
import time
import uuid

SOURCE = "yep-portal-postgres-test-1"
QUERY = """
select json_build_object('revision',(select version_num from alembic_version),
'tables',(select count(*) from pg_tables where schemaname='public'),
'users',(select count(*) from user_account),'documents',(select count(*) from financial_document),
'payments',(select count(*) from payment),'files',(select count(*) from file_object),
'orphan_allocations',(select count(*) from payment_allocation a left join payment p
on p.id=a.payment_id where p.id is null))::text
"""

def run(*args):
    return subprocess.check_output(["docker",*args],text=True).strip()

def stats(container, user, database):
    return json.loads(run("exec",container,"psql","-XAt","-v","ON_ERROR_STOP=1",
                          "-U",user,"-d",database,"-c",QUERY))

def main():
    if run("inspect","--format","{{.Config.Image}}",SOURCE)!="postgres:16-alpine":
        raise RuntimeError("Expected the local PG16 test service.")
    before=stats(SOURCE,"yep","yep_test")
    label=uuid.uuid4().hex
    container=run("run","-d","--rm","--network","none","--label","yep.restore-drill="+label,
                  "--tmpfs","/var/lib/postgresql/data","-e","POSTGRES_PASSWORD="+secrets.token_hex(32),
                  "postgres:16-alpine")
    try:
        for _ in range(45):
            if subprocess.run(["docker","exec",container,"pg_isready","-h","127.0.0.1","-U","postgres"],
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
            time.sleep(1)
        run("exec",container,"createdb","-U","postgres","restored")
        with subprocess.Popen(["docker","exec",SOURCE,"pg_dump","-U","yep","-Fc","yep_test"],
                              stdout=subprocess.PIPE) as dump:
            subprocess.run(["docker","exec","-i",container,"pg_restore","--exit-on-error","--no-owner",
                            "--no-privileges","-U","postgres","-d","restored"],stdin=dump.stdout,check=True)
            dump.stdout.close()
            if dump.wait(): raise RuntimeError("pg_dump failed")
        after=stats(container,"postgres","restored")
        if after!=before or after["orphan_allocations"]:raise RuntimeError("Consistency check failed")
        print(json.dumps(after))
    finally:
        if run("inspect","--format",'{{index .Config.Labels "yep.restore-drill"}}',container)==label:
            run("stop",container)

if __name__=="__main__":main()
