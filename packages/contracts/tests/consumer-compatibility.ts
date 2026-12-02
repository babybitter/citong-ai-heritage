/** Compile generated outputs against the actual accepted T042 consumer contracts. */
import type { components, paths } from '../src/openapi.js'
import type {
  Account, Capabilities, ProjectPage, Session,
} from '../../../frontend/src/services/contracts.js'

type Generated = components['schemas']
declare const account: Generated['AccountResponse']
declare const login: Generated['LoginResponse']
declare const session: Generated['SessionResponse']
declare const page: Generated['ProjectPageResponse']
declare const capabilities: Generated['CapabilitiesResponse']

const acceptedAccount: Account = account
const acceptedLogin: Session = login
const acceptedSession: Session = session
const acceptedPage: ProjectPage = page
const acceptedCapabilities: Capabilities = capabilities
void [acceptedAccount, acceptedLogin, acceptedSession, acceptedPage, acceptedCapabilities]

const aboveSafeInteger: Generated['VersionString'] = '9007199254740993'
const legacyInput: Generated['StatusRequest'] = {
  status: 'active', expected_security_version: 1, reason: 'SIM compatibility',
}
const currentInput: Generated['StatusRequest'] = {
  status: 'active', expected_security_version: aboveSafeInteger, reason: 'SIM canonical',
}
void [legacyInput, currentInput]

// @ts-expect-error Versions returned by the server are never JavaScript numbers.
const badVersion: Generated['VersionString'] = 9007199254740993
// @ts-expect-error Existing 204 responses never define a JSON response body.
type LogoutJson = paths['/api/auth/logout']['post']['responses'][204]['content']['application/json']
// T040 now registers the real transport. Missing production domain adapters still return 503.
type Upload = paths['/api/projects/{project_id}/uploads']['post']['responses'][201]['content']['application/json']
declare const upload: Upload
const uploadOperation: string = upload.operation_id
// @ts-expect-error New upload CAS versions never accept a numeric representation.
const numericUploadVersion: Generated['ConfirmUpload']['expected_upload_version'] = 3
const canonicalUploadVersion: Generated['ConfirmUpload']['expected_upload_version'] = '3'
// @ts-expect-error The binary 204 upload response has no JSON content.
type UploadJson = paths['/api/projects/{project_id}/uploads/{upload_id}/content']['put']['responses'][204]['content']['application/json']
void [uploadOperation, numericUploadVersion, canonicalUploadVersion]
// @ts-expect-error Arbitrary raw input is not an error field key.
const unknownField: NonNullable<Generated['ErrorDetail']['fields']> = ['secret_from_request']
void [badVersion, unknownField]

