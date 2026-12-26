# Signing the Windows filter driver

`avfltr.sys` is built and analysed, but Windows loads it only when it is signed, so it is not released. Loading it needs
test signing, which belongs in a disposable virtual machine and never on a computer you work on.

## Test it in a virtual machine

1. In an elevated PowerShell: create a Hyper-V machine from a Windows evaluation image (check its licence), and take a
   checkpoint.
2. Inside it: `bcdedit /set testsigning on`, restart, then `verifier /standard /driver avfltr.sys`.
3. Build the driver (`native/windows-driver/build.py`) and copy `avfltr.sys` and `avfltr.inf` in. Sign `avfltr.sys` with a
   test certificate that the machine trusts (`New-SelfSignedCertificate -Type CodeSigningCert`,
   `Set-AuthenticodeSignature`), make the catalog from those two files (`New-FileCatalog -CatalogVersion 2.0`, named
   `avfltr.cat`) and sign it the same way.
4. From a signed-in desktop (not a remote session, which cannot start the second user's program), with `AVFLTR_USER` and
   `AVFLTR_PASSWORD` set: `python vm_test.py <folder>`. Go back to the checkpoint afterwards.

## To release it

1. An extended validation code signing certificate, and an account in the Microsoft Partner Center hardware programme.
2. A filter altitude assigned by Microsoft; replace the placeholder `370030` in `avfltr.inf`.
3. Attestation signing (or the hardware lab kit tests) through the Partner Center.

`av driver kernel install` never changes boot or signing settings.
