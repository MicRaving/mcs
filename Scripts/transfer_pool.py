"""Write only the transfer-outcomes pool: ``temp/pb_transfer.csv``.

The pool of rows coded ``outcome_scope = transfer`` is a product of its own (the core
pools never contain it).  ``publication_bias.py --include-transfer`` writes it as one of
many steps of a full Recompute; this script is that one step alone, so the Analysis tab's
"Compute the transfer pool" button needs minutes, not a full rebuild, and touches no
other table or figure.

Run:  python Scripts/transfer_pool.py [--include-fully-within]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--include-fully-within", action="store_true",
                    help="Include fully-within (single-arm, no-control) studies (default: excluded).")
    args = ap.parse_args()
    os.environ["INCLUDE_TRANSFER"] = "1"
    if args.include_fully_within:
        os.environ["INCLUDE_FULLY_WITHIN"] = "1"
    import suite_common as SC
    SC.announce_fully_within("transfer pool")
    import analysis_multiverse_meta as AM
    pooled = AM.write_transfer_product(AM.TEMP)
    if pooled is None:                       # the switch is read from the environment set above
        print("transfer pool: nothing written")
        return 1
    print(f"transfer pool: {len(pooled)} line(s) -> temp/pb_transfer.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
