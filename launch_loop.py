"""Get Amadou's free Oracle Arm server in Madrid (GitHub Actions).

Each run keeps trying for up to LOOP_MINUTES (default 50): one launch attempt
about every 150 s (Oracle rate-limits faster retries), alternating 4 OCPU / 24 GB
and 1 OCPU / 6 GB. Once a smaller server exists, it tries to grow it to
4 OCPU / 24 GB. Stops early on success. Prints one line per attempt.
"""
import base64
import os
import sys
import time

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


def attempt(i: int) -> bool:
    existing = [
        x for x in compute.list_instances(tenancy, display_name=NAME).data
        if x.lifecycle_state not in ("TERMINATED", "TERMINATING")
    ]

    if existing:
        inst = existing[0]
        ocpus = int(inst.shape_config.ocpus)
        if ocpus >= 4:
            out(f"DONE: {NAME} is {inst.lifecycle_state} at full size (4 OCPU / 24 GB). Disable this workflow.")
            return True
        if inst.lifecycle_state != "RUNNING":
            out(f"{NAME} is {inst.lifecycle_state} at {ocpus} OCPU, waiting")
            return False
        try:
            compute.update_instance(
                inst.id,
                oci.core.models.UpdateInstanceDetails(
                    shape_config=oci.core.models.UpdateInstanceShapeConfigDetails(**FULL)
                ),
            )
            out(f"GROWING {NAME} from {ocpus} to 4 OCPU (it reboots once)")
            return True
        except oci.exceptions.ServiceError as e:
            out(f"grow from {ocpus} OCPU: {e.status} {e.message}")
        return False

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

    size = FULL if i % 2 == 0 else SMALL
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
    return False


deadline = time.time() + 60 * int(os.environ.get("LOOP_MINUTES", "50"))
i = int(os.environ.get("GITHUB_RUN_NUMBER", "0"))
while True:
    try:
        if attempt(i):
            break
    except oci.exceptions.ServiceError as e:
        out(f"oracle error: {e.status} {e.message}")
    i += 1
    if time.time() + 150 > deadline:
        break
    time.sleep(150)
