import pytest

from app.cloud_backup import CloudTransport
from app.local_errors import OperationError
from app.local_operations import local_connection


def test_cloud_transport_requires_explicit_host_and_tls():
    dsn = "host=db.internal port=5432 dbname=reader user=reader password=example"
    assert CloudTransport().validate(dsn)["sslmode"] == "require"
    for suffix in (" sslmode=disable", " sslmode=prefer", " hostaddr=127.0.0.1", " options=-cfoo"):
        with pytest.raises(OperationError):
            CloudTransport().validate(dsn + suffix)
    assert CloudTransport(True).validate(dsn + " sslmode=disable")["sslmode"] == "disable"
    with pytest.raises(OperationError):
        CloudTransport().validate("host=db1,db2 port=5432 dbname=reader user=reader")


def test_local_backup_still_rejects_remote_database():
    with pytest.raises(OperationError):
        local_connection("host=db.internal port=5432 dbname=reader user=reader")
