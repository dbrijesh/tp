p = "tests/test_enh25_interfaces.py"
s = open(p, encoding="utf-8").read()
old = '''                assert (iface.get("host_file_name") or code) in run.params_json.get("file", (iface.get("host_file_name") or code)) or True
'''
new = '''                from app.models.fileops import FileInstance
                assert (await s.get(FileInstance, run.file_instance_id)).name.startswith(iface.get("host_file_name") or code), code          # FOPS-35: the file carries the host file name
'''
assert old in s
open(p, "w", encoding="utf-8").write(s.replace(old, new, 1))
