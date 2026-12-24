# Signing the Windows filter driver

`avfltr.sys` is built and analysed, but Windows loads it only when it is signed, so it is not released. Loading it needs
test signing, which belongs in a disposable virtual machine and never on a computer you work on.

## Test it in a virtual machine

1. In an elevated PowerShell: create a Hyper-V machine from a Windows evaluation image (check its licence), and take a
   checkpoint.
2. Inside it: `bcdedit /set testsigning on`, restart, then `verifier /standard /driver avfltr.sys`.
3. Build the driver (`native/windows-driver/build.py`), sign it with a test certificate (`New-SelfSignedCertificate`,
   `signtool sign`, `inf2cat`), copy the folder in.
4. `python vm_test.py <folder>`. Go back to the checkpoint afterwards.

## To release it

1. An extended validation code signing certificate, and an account in the Microsoft Partner Center hardware programme.
2. A filter altitude assigned by Microsoft; replace the placeholder `370030` in `avfltr.inf`.
3. Attestation signing (or the hardware lab kit tests) through the Partner Center.

`av driver kernel install` never changes boot or signing settings.
