### Version 1.6.2:
- Improved miapply NTP timing and prevented duplicate unlock submissions, details in #16
- Fixed miapply stopping after failures instead of continuing on later nights, details in #17

### Version 1.6.1:
- Improved miapply timing accuracy with NTP offset, multiple NTP servers, and resync before midnight, details in #15

### Version 1.6.0:
- Added mibeta for Xiaomi Community Beta testing.
- Added the micommunity command to choose between miapply and mibeta.
- miapply is now part of micommunity.
- The beta testing client is now part of the library.
- Fixed a crash on an unknown apply_result.

### Version 1.5.4:
- The repository has been restructured as a Python library. The script apply.py is provided as an example.
