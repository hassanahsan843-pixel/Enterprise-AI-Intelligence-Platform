"""Create the object-storage buckets if they do not exist. Safe to run repeatedly."""

import asyncio

from botocore.exceptions import ClientError

from app.core.config import get_settings
from app.core.resources import Resources


async def main() -> None:
    resources = Resources(get_settings())
    try:
        async with resources.s3() as client:
            for bucket in resources.settings.buckets:
                try:
                    await client.head_bucket(Bucket=bucket)
                    print(f"bucket exists: {bucket}")
                except ClientError as exc:
                    if exc.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
                        raise
                    await client.create_bucket(Bucket=bucket)
                    print(f"bucket created: {bucket}")
    finally:
        await resources.close()


if __name__ == "__main__":
    asyncio.run(main())
