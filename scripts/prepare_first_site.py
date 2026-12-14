"""Prepare a private canonical review record only. No signature or activation."""
from pathlib import Path
import json
import sys


def review(host, root):
    from scripts.build_station_host import _file
    from workbench import local_operator as op, station_deployment as dep
    from workbench.custody_issuer import _point
    from workbench.deployment_identity import android_set
    from workbench.device_lease import DeviceLease
    DeviceLease.private(root.lstat(),directory=True)
    binding=op.source(root/'CONFIG',root/'JOURNAL',root/'RECEIPT',initial=True)
    _,intent=op.inputs(binding,root/'PROFILE',root/'TASK')
    public=op._private(root/'issuer.pem',8192)
    _point(public)
    epoch,artifacts=json.loads(op._private(root/'installed-set.json',8192))
    if type(epoch) is not int or not 0<epoch<2**63:
        raise ValueError('first_site_epoch')
    android_set(artifacts)
    return dep._encode(['workbench.foreground-site/1',_file(host)[0],binding[0],
                        binding[2],intent,dep._sha(public),epoch,artifacts])


if __name__=='__main__':
    if len(sys.argv)!=2 or not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit('use python3.12 -I -S scripts/prepare_first_site.py HOST_DIRECTORY')
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from workbench import local_operator as op, station_deployment as dep
    directory=Path(sys.argv[1]).resolve(strict=True)
    root=directory/'first-session'
    data=review(directory/'workbench-host',root)
    op._publish(root/'review.json',data)
    print('private review only; not current or approved',dep._sha(data))
