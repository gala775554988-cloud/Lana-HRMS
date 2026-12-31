"""Create a private deployment env file without emitting key material."""
import argparse, os
from pathlib import Path
from cryptography.fernet import Fernet

def generate(destination):
    path=Path(destination)
    values=['# Set MADAR_DOMAIN to the actual deployment hostname.','MADAR_DOMAIN=hr.example.invalid','MADAR_IMAGE_TAG=rc53']
    values += [name+'='+Fernet.generate_key().decode() for name in ('MADAR_MFA_KEY','MADAR_BANK_KEY','MADAR_BACKUP_KEY')]
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    try:
        with os.fdopen(fd,'w') as stream:
            stream.write('\n'.join(values)+'\n');stream.flush();os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True);raise
    return path
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('destination',nargs='?',default='.env')
    print('Created private configuration:',generate(p.parse_args().destination))
