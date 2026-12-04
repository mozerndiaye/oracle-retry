"""Get Amadou's free Oracle Arm server in Madrid, run every 5 minutes by GitHub Actions.

One launch attempt per run (Oracle rate-limits rapid retries), alternating sizes:
even runs try 4 OCPU / 24 GB, odd runs try 1 OCPU / 6 GB. Once a smaller server
exists, later runs try to grow it to 4 OCPU / 24 GB. Prints one status line.
"""
import base64
import os
import sys

import oci

REGION = "eu-madrid-1"
NAME = "oracle-server"
FULL = {"ocpus": 4, "memory_in_gbs": 24}
SMALL = {"ocpus": 1, "memory_in_gbs": 6}

key = os.environ["OCI_KEY"]
config = {
    "user": os.environ["OCI_USER"],
    "fingerprint": os.environ["OCI_FINGERPRINT"],
    "tenancy": os.environ["OCI_TENANCY"],
    "region": REGION,
    "key_content": key,
}
oci.config.validate_config(config)
tenancy = config["tenancy"]
compute = oci.core.ComputeClient(config)
network = oci.core.VirtualNetworkClient(config)
identity = oci.identity.IdentityClient(config)


def out(msg: str) -> None:
    print(msg)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(msg + "\n")


existing = [
    i for i in compute.list_instances(tenancy, display_name=NAME).data
    if i.lifecycle_state not in ("TERMINATED", "TERMINATING")
]

if existing:
    inst = existing[0]
    ocpus = int(inst.shape_config.ocpus)
    if ocpus >= 4:
        out(f"DONE: {NAME} is {inst.lifecycle_state} at full size (4 OCPU / 24 GB). Disable this workflow.")
        sys.exit(0)
    if inst.lifecycle_state != "RUNNING":
        out(f"{NAME} is {inst.lifecycle_state} at {ocpus} OCPU, waiting")
        sys.exit(0)
    try:
        compute.update_instance(
            inst.id,
            oci.core.models.UpdateInstanceDetails(
                shape_config=oci.core.models.UpdateInstanceShapeConfigDetails(**FULL)
            ),
        )
        out(f"GROWING {NAME} from {ocpus} to 4 OCPU (it reboots once)")
    except oci.exceptions.ServiceError as e:
        out(f"grow from {ocpus} OCPU: {e.status} {e.message}")
    sys.exit(0)

ad = identity.list_availability_domains(tenancy).data[0].name
subnet = network.list_subnets(tenancy, display_name="server-subnet").data[0].id
image = compute.list_images(
    tenancy,
    operating_system="Canonical Ubuntu",
    operating_system_version="24.04",
    shape="VM.Standard.A1.Flex",
    sort_by="TIMECREATED",
    sort_order="DESC",
).data[0].id

run = int(os.environ.get("GITHUB_RUN_NUMBER", "0"))
size = FULL if run % 2 == 0 else SMALL
user_data = os.environ["SERVER_INIT_B64"]
base64.b64decode(user_data, validate=True)  # fail early if the secret was pasted wrong

details = oci.core.models.LaunchInstanceDetails(
    compartment_id=tenancy,
    availability_domain=ad,
    display_name=NAME,
    shape="VM.Standard.A1.Flex",
    shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(**size),
    source_details=oci.core.models.InstanceSourceViaImageDetails(
        image_id=image, boot_volume_size_in_gbs=100
    ),
    create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet, assign_public_ip=True),
    is_pv_encryption_in_transit_enabled=True,
    metadata={"user_data": user_data},
)
try:
    inst = compute.launch_instance(details).data
    out(f"LAUNCHED {NAME} with {size['ocpus']} OCPU / {size['memory_in_gbs']} GB")
except oci.exceptions.ServiceError as e:
    out(f"try {size['ocpus']} OCPU: {e.status} {e.message}")
