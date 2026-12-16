import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';
import 'package:training_app/features/management/presentation/widgets/employee_form_fields.dart';

class EmployeeProfileFormScreen extends ConsumerStatefulWidget {
  final int employeeId;
  final DirectoryEmployee? initialEmployee;

  const EmployeeProfileFormScreen({
    super.key,
    required this.employeeId,
    required this.initialEmployee,
  });

  @override
  ConsumerState<EmployeeProfileFormScreen> createState() =>
      _EmployeeProfileFormScreenState();
}

class _EmployeeProfileFormScreenState
    extends ConsumerState<EmployeeProfileFormScreen> {
  static const _clearManager = -2;

  var _formKey = GlobalKey<FormState>();
  final _scrollController = ScrollController();
  late final TextEditingController _displayNameController;
  late final TextEditingController _designationController;
  ProfileFields _privateProfile = const {};
  late final String? _account;
  DirectoryEmployee? _hydratedEmployee;
  bool _initialized = false;
  late int _departmentId;
  late int _jobRoleId;
  late DateTime? _dateJoined;
  late int _managerChoice;
  bool _isSaving = false;
  bool _isReloading = false;
  ApiError? _recoveryError;

  bool get _isBusy => _isSaving || _isReloading;
  bool _saveCompleted = false;
  CancelToken? _activeRequest;
  String? _serverError;
  String? _serverValidationError;
  Map<String, String> _fieldErrors = const {};

  DirectoryEmployee? get _resolvedEmployee =>
      _hydratedEmployee ??
      (widget.initialEmployee?.id == widget.employeeId
          ? widget.initialEmployee
          : null);

  DirectoryEmployee get _original => _resolvedEmployee!;

  bool get _isDirty {
    if (!_initialized) return false;
    final original = _resolvedEmployee;
    if (original == null || original.id != widget.employeeId) return false;
    return _displayNameController.text.trim() != original.displayName ||
        _designationController.text.trim() != (original.designation ?? '') ||
        _privateProfile.isNotEmpty ||
        _departmentId != original.department.id ||
        _jobRoleId != original.jobRole.id ||
        _dateJoined == null ||
        _formatDate(_dateJoined!) != original.dateJoined ||
        _selectedReportingManagerId != original.reportingManagerId;
  }

  int? get _selectedReportingManagerId =>
      _managerChoice == _clearManager ? null : _managerChoice;

  @override
  void initState() {
    super.initState();
    final auth = ref.read(authControllerProvider);
    _account = managementAccount(auth);
    _displayNameController = TextEditingController();
    _designationController = TextEditingController();
    _departmentId = 0;
    _jobRoleId = 0;
    _dateJoined = null;
    _managerChoice = _clearManager;

    final employee = widget.initialEmployee;
    final identity = auth is AuthAuthenticated ? auth.identity : null;
    final incompletePrivate =
        employee != null &&
        employee.profile == null &&
        identity != null &&
        canEditEmployeePrivateProfile(identity) &&
        identity.capabilities.contains('organization.view_employee');
    if (employee != null &&
        employee.id == widget.employeeId &&
        !incompletePrivate) {
      _initFromEmployee(employee);
    }
  }

  void _initFromEmployee(DirectoryEmployee employee) {
    _hydratedEmployee = employee;
    _displayNameController.text = employee.displayName;
    _designationController.text = employee.designation ?? '';
    _departmentId = employee.department.id;
    _jobRoleId = employee.jobRole.id;
    _dateJoined = _parseDate(employee.dateJoined);
    _managerChoice = employee.reportingManagerId ?? _clearManager;
    _initialized = true;
  }

  @override
  void dispose() {
    _activeRequest?.cancel('Employee form disposed');
    _scrollController.dispose();
    _displayNameController.dispose();
    _designationController.dispose();
    super.dispose();
  }

  DateTime? _parseDate(String? value) {
    if (value == null) return null;
    try {
      return DateTime.parse(value);
    } on FormatException {
      return null;
    }
  }

  String _formatDate(DateTime value) =>
      '${value.year.toString().padLeft(4, '0')}-'
      '${value.month.toString().padLeft(2, '0')}-'
      '${value.day.toString().padLeft(2, '0')}';

  Map<String, String> _fieldErrorsFrom(ApiError error) {
    final details = error.details;
    if (details is! Map) return const {};
    final result = <String, String>{};
    for (final field in [
      'display_name',
      'department',
      'job_role',
      'reporting_manager',
      'date_joined',
      'designation',
    ]) {
      final value = details[field];
      if (value is String && value.isNotEmpty) {
        result[field] = value;
      } else if (value is List && value.isNotEmpty) {
        result[field] = value.map((item) => item.toString()).join(' ');
      }
    }
    return result;
  }

  String? _nonFieldErrorFrom(ApiError error) {
    final details = error.details;
    if (details is! Map) return null;
    final privateErrors = employeeFormMessages(details['private_profile'])
        .map(context.tr)
        .join('\n');
    if (privateErrors.isNotEmpty) return privateErrors;
    final value = details['non_field_errors'];
    if (value is String && value.isNotEmpty) return value;
    if (value is List && value.isNotEmpty) {
      return value.map((item) => item.toString()).join(' ');
    }
    return null;
  }

  String? _required(String? value) => value == null || value.trim().isEmpty
      ? context.tr('Name is required.')
      : null;

  Future<void> _chooseDate() async {
    final now = DateTime.now();
    final selected = await showDatePicker(
      context: context,
      initialDate: _dateJoined ?? now,
      firstDate: DateTime(1900),
      lastDate: DateTime(2100),
    );
    if (selected != null && mounted) {
      setState(() {
        _dateJoined = DateTime(selected.year, selected.month, selected.day);
        _clearServerErrors();
      });
    }
  }

  void _clearServerErrors() {
    _serverError = null;
    _serverValidationError = null;
    _fieldErrors = const {};
  }

  Future<void> _leave() async {
    if (!_isDirty || _isBusy) {
      if (mounted) context.pop();
      return;
    }
    final discard = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const LocalizedText('Discard changes?'),
        content: const LocalizedText('Your unsaved changes will be lost.'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const LocalizedText('Keep editing'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const LocalizedText('Discard'),
          ),
        ],
      ),
    );
    if (discard == true && mounted) context.pop();
  }

  void _onPopInvoked(bool didPop, Object? result) {
    if (!didPop && !_isBusy) _leave();
  }

  bool _requiresSignIn(ApiError error) =>
      error.statusCode == 401 && error.code != 'authentication_retry_required';

  Future<void> _reloadProfile() async {
    if (_isBusy || _recoveryError == null) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const LocalizedText('Reload employee profile?'),
        content: const LocalizedText(
          'Reloading replaces your unsaved changes with the current profile.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const LocalizedText('Keep editing'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const LocalizedText('Reload current status'),
          ),
        ],
      ),
    );
    if (confirmed != true ||
        !mounted ||
        _isBusy ||
        managementAccount(ref.read(authControllerProvider)) != _account) {
      return;
    }
    final request = CancelToken();
    _activeRequest = request;
    setState(() => _isReloading = true);
    try {
      final employee = await ref
          .read(managementRepositoryProvider)
          .employee(widget.employeeId, cancelToken: request);
      if (!mounted ||
          request.isCancelled ||
          managementAccount(ref.read(authControllerProvider)) != _account) {
        return;
      }
      if (employee.id != widget.employeeId ||
          employee.profileRevision?.isNotEmpty != true) {
        throw ApiError(message: 'Employee details could not be loaded.');
      }
      setState(() {
        _formKey = GlobalKey<FormState>();
        _privateProfile = const {};
        _recoveryError = null;
        _initFromEmployee(employee);
        _clearServerErrors();
      });
      ref.invalidate(directoryEmployeeProvider(widget.employeeId));
      ref.invalidate(employeeEditChoicesProvider(widget.employeeId));
    } catch (error) {
      if (!mounted || request.isCancelled) return;
      final apiError = error is ApiError ? error : ApiError.unexpected();
      if (_requiresSignIn(apiError)) {
        await ref.read(authControllerProvider.notifier).logout();
      } else {
        setState(() => _serverError = apiError.message);
      }
    } finally {
      if (mounted && identical(_activeRequest, request)) {
        setState(() {
          _isReloading = false;
          _activeRequest = null;
        });
      }
    }
  }

  Future<void> _save() async {
    if (_isBusy ||
        _recoveryError != null ||
        !_isDirty ||
        !_formKey.currentState!.validate()) {
      return;
    }
    final auth = ref.read(authControllerProvider);
    if (auth is! AuthAuthenticated ||
        managementAccount(auth) != _account ||
        !canEditEmployee(auth.identity)) {
      setState(() {
        _serverError = context.tr(
          'Your account or permissions changed. Reopen this employee to continue.',
        );
      });
      return;
    }
    if (_dateJoined == null) {
      setState(() {
        _serverError = context.tr(
          'The current join date is unavailable. Refresh and try again.',
        );
      });
      return;
    }

    final request = CancelToken();
    _activeRequest = request;
    final updateReportingManager =
        _selectedReportingManagerId != _original.reportingManagerId;
    setState(() {
      _isSaving = true;
      _clearServerErrors();
    });
    try {
      await ref
          .read(employeeProfileMutationProvider)
          .save(
            original: _original,
            displayName: _displayNameController.text.trim(),
            departmentId: _departmentId,
            jobRoleId: _jobRoleId,
            dateJoined: _formatDate(_dateJoined!),
            updateReportingManager: updateReportingManager,
            reportingManagerId: updateReportingManager
                ? _selectedReportingManagerId
                : null,
            designation:
                _designationController.text.trim() ==
                    (_original.designation ?? '')
                ? null
                : _designationController.text.trim(),
            privateProfile: _privateProfile,
            cancelToken: request,
          );
      if (!mounted ||
          request.isCancelled ||
          managementAccount(ref.read(authControllerProvider)) != _account) {
        return;
      }
      final affectsChart =
          updateReportingManager ||
          _displayNameController.text.trim() != _original.displayName ||
          _designationController.text.trim() != (_original.designation ?? '') ||
          _departmentId != _original.department.id ||
          _jobRoleId != _original.jobRole.id;
      ref.invalidate(directoryEmployeeProvider(widget.employeeId));
      ref.invalidate(employeeDirectoryProvider);
      if (affectsChart) {
        ref.invalidate(organizationChartProvider);
      }
      setState(() => _saveCompleted = true);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: LocalizedText(context.tr('Employee profile saved.'))),
      );
      context.pop(true);
    } catch (error) {
      if (!mounted || request.isCancelled) return;
      final apiError = error is ApiError ? error : ApiError.unexpected();
      if (_requiresSignIn(apiError)) {
        await ref.read(authControllerProvider.notifier).logout();
        return;
      }
      setState(() {
        if (apiError.statusCode == 409 ||
            (apiError.statusCode == 401 &&
                apiError.code == 'authentication_retry_required')) {
          _recoveryError = apiError;
          return;
        }
        _serverError = apiError.statusCode == 403
            ? context.tr('You are not authorized to edit this employee.')
            : context.tr(apiError.message);
        _serverValidationError = apiError.statusCode == 403
            ? null
            : _nonFieldErrorFrom(apiError);
        _fieldErrors = _fieldErrorsFrom(apiError);
      });
      if (_scrollController.hasClients) {
        _scrollController.jumpTo(0);
      }
    } finally {
      if (mounted) {
        setState(() {
          _isSaving = false;
          if (identical(_activeRequest, request)) _activeRequest = null;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    ref.listen<AuthState>(authControllerProvider, (_, next) {
      if (managementAccount(next) != _account) {
        _activeRequest?.cancel('Account changed');
      }
    });
    ref.listen<AsyncValue<EmployeeEditChoices>>(
      employeeEditChoicesProvider(widget.employeeId),
      (_, next) {
        final error = next.error;
        if (error is ApiError && _requiresSignIn(error)) {
          ref.read(authControllerProvider.notifier).logout();
        }
      },
    );
    final auth = ref.watch(authControllerProvider);
    final permitted =
        auth is AuthAuthenticated &&
        managementAccount(auth) == _account &&
        canEditEmployee(auth.identity);
    final canViewEmployee =
        auth is AuthAuthenticated &&
        auth.identity.capabilities.contains('organization.view_employee');
    final mismatchedInitial =
        widget.initialEmployee != null &&
        widget.initialEmployee!.id != widget.employeeId;
    final needsHydration =
        permitted && !mismatchedInitial && !_initialized && canViewEmployee;

    if (needsHydration) {
      ref.listen<AsyncValue<DirectoryEmployee>>(
        directoryEmployeeProvider(widget.employeeId),
        (_, next) {
          final error = next.error;
          if (error is ApiError && _requiresSignIn(error)) {
            ref.read(authControllerProvider.notifier).logout();
          }
        },
      );
    }
    final hydratedAsync = needsHydration
        ? ref.watch(directoryEmployeeProvider(widget.employeeId))
        : null;
    if (hydratedAsync?.asData?.value case final loaded?
        when !_initialized && loaded.id == widget.employeeId) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && !_initialized) {
          setState(() => _initFromEmployee(loaded));
        }
      });
    }

    final resolved = _resolvedEmployee;
    final choices = (permitted && _initialized && resolved != null)
        ? ref.watch(employeeEditChoicesProvider(widget.employeeId))
        : null;

    Widget body;
    if (!permitted) {
      body = const _EmployeeFormNotice(
        message: 'This account cannot edit employee profiles.',
        isError: true,
      );
    } else if (mismatchedInitial || (!_initialized && !needsHydration)) {
      body = const _EmployeeFormNotice(
        message: 'Employee details are unavailable. Return to the directory and open the record again.',
        isError: true,
      );
    } else if (!_initialized && hydratedAsync != null) {
      body = hydratedAsync.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, _) {
          final unavailable =
              error is ApiError &&
              (error.statusCode == 403 || error.statusCode == 404);
          return _EmployeeFormNotice(
            message: unavailable
                ? 'Employee details are unavailable. Return to the directory and open the record again.'
                : error is ApiError
                ? error.message
                : 'Employee details could not be loaded.',
            isError: true,
            onRetry: unavailable
                ? null
                : () => ref.invalidate(
                    directoryEmployeeProvider(widget.employeeId),
                  ),
          );
        },
        data: (loaded) => loaded.id != widget.employeeId
            ? const _EmployeeFormNotice(
                message: 'Employee details are unavailable. Return to the directory and open the record again.',
                isError: true,
              )
            : const Center(child: CircularProgressIndicator()),
      );
    } else if (choices == null) {
      body = const Center(child: CircularProgressIndicator());
    } else {
      body = choices.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (error, _) => _EmployeeFormNotice(
          message: error is ApiError
              ? error.message
              : 'Employee edit choices could not be loaded.',
          isError: true,
          onRetry: () =>
              ref.invalidate(employeeEditChoicesProvider(widget.employeeId)),
        ),
        data: (options) =>
            _buildForm(options, canEditEmployeePrivateProfile(auth.identity)),
      );
    }

    return PopScope<Object?>(
      canPop: _saveCompleted || (!_isDirty && !_isBusy),
      onPopInvokedWithResult: _onPopInvoked,
      child: Scaffold(
        appBar: AppBar(title: const LocalizedText('Edit employee')),
        body: SafeArea(child: body),
      ),
    );
  }

  Widget _buildForm(EmployeeEditChoices choices, bool privateEditable) {
    final departments = _withCurrentReference(
      choices.departments,
      _original.department,
    );
    final jobRoles = _withCurrentReference(choices.jobRoles, _original.jobRole);
    final managers = choices.reportingManagers;
    final currentManagerIsListed = managers.any(
      (employee) => employee.id == _original.reportingManagerId,
    );
    final currentDepartmentAvailable = departments.any(
      (item) => item.id == _departmentId,
    );
    final currentJobRoleAvailable = jobRoles.any(
      (item) => item.id == _jobRoleId,
    );
    return Form(
      key: _formKey,
      child: ListView(
        controller: _scrollController,
        padding: const EdgeInsets.all(20),
        children: [
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                context.tr('Update employee profile'),
                style: Theme.of(context).textTheme.headlineSmall,
              ),
              const SizedBox(height: 8),
              Text(
                context.tr(
                  'Employee code, login access, groups and employment status are protected.',
                ),
                style: Theme.of(context).textTheme.bodyMedium,
              ),
              const SizedBox(height: 20),
              if (_recoveryError case final error?)
                _EmployeeFormNotice(
                  message: error.message,
                  isError: true,
                  onRetry: _isBusy ? null : _reloadProfile,
                  retryLabel: 'Reload current status',
                ),
              if (_serverError != null)
                _EmployeeFormNotice(message: _serverError!, isError: true),
              if (_serverValidationError != null)
                _EmployeeFormNotice(
                  message: _serverValidationError!,
                  isError: true,
                ),
              TextFormField(
                controller: _displayNameController,
                enabled: !_isBusy,
                textCapitalization: TextCapitalization.words,
                textInputAction: TextInputAction.next,
                maxLength: 150,
                decoration: InputDecoration(
                  labelText: context.tr('Display name'),
                  errorText: _fieldErrors['display_name'] == null
                      ? null
                      : context.tr(_fieldErrors['display_name']!),
                ),
                validator: _required,
                onChanged: (_) => _clearErrorsWithRebuild(),
              ),
              const SizedBox(height: 16),
              TextFormField(
                controller: _designationController,
                enabled: !_isBusy,
                maxLength: 150,
                decoration: InputDecoration(
                  labelText: context.tr('Designation'),
                  errorText: _fieldErrors['designation'] == null
                      ? null
                      : context.tr(_fieldErrors['designation']!),
                ),
                onChanged: (_) => _clearErrorsWithRebuild(),
              ),
              SearchableEmployeeChoice(
                initialValue: currentDepartmentAvailable ? _departmentId : null,
                decoration: InputDecoration(
                  labelText: context.tr('Department'),
                  errorText: _fieldErrors['department'] == null
                      ? null
                      : context.tr(_fieldErrors['department']!),
                ),
                items: departments
                    .map(
                      (item) => DropdownMenuItem(
                        value: item.id,
                        child: Text(
                          item.isActive
                              ? item.name
                              : context.tr('{name} (inactive)', {
                                  'name': item.name,
                                }),
                        ),
                      ),
                    )
                    .toList(),
                onChanged: _isBusy
                    ? null
                    : (value) {
                        if (value != null) {
                          setState(() {
                            _departmentId = value;
                            _clearServerErrors();
                          });
                        }
                      },
              ),
              const SizedBox(height: 16),
              SearchableEmployeeChoice(
                initialValue: currentJobRoleAvailable ? _jobRoleId : null,
                decoration: InputDecoration(
                  labelText: context.tr('Job role'),
                  errorText: _fieldErrors['job_role'] == null
                      ? null
                      : context.tr(_fieldErrors['job_role']!),
                ),
                items: jobRoles
                    .map(
                      (item) => DropdownMenuItem(
                        value: item.id,
                        child: Text(
                          item.isActive
                              ? item.name
                              : context.tr('{name} (inactive)', {
                                  'name': item.name,
                                }),
                        ),
                      ),
                    )
                    .toList(),
                onChanged: _isBusy
                    ? null
                    : (value) {
                        if (value != null) {
                          setState(() {
                            _jobRoleId = value;
                            _clearServerErrors();
                          });
                        }
                      },
              ),
              const SizedBox(height: 16),
              InputDecorator(
                decoration: InputDecoration(
                  labelText: context.tr('Date joined'),
                  errorText: _fieldErrors['date_joined'] == null
                      ? null
                      : context.tr(_fieldErrors['date_joined']!),
                  border: const OutlineInputBorder(),
                ),
                child: Semantics(
                  button: true,
                  label: context.tr('Date joined: {date}', {
                    'date': _dateJoined == null
                        ? context.tr('Unavailable')
                        : _formatDate(_dateJoined!),
                  }),
                  child: TextButton.icon(
                    onPressed: _isBusy ? null : _chooseDate,
                    icon: const Icon(Icons.calendar_today_outlined),
                    label: Text(
                      _dateJoined == null
                          ? context.tr('Unavailable')
                          : _formatDate(_dateJoined!),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 16),
              SearchableEmployeeChoice(
                initialValue: _managerChoice,
                decoration: InputDecoration(
                  labelText: context.tr('Reporting manager'),
                  helperText: context.tr(
                    'Choose an employee or clear the current manager.',
                  ),
                  errorText: _fieldErrors['reporting_manager'] == null
                      ? null
                      : context.tr(_fieldErrors['reporting_manager']!),
                ),
                items: [
                  if (_original.reportingManagerId != null &&
                      !currentManagerIsListed)
                    DropdownMenuItem(
                      value: _original.reportingManagerId,
                      child: Text(
                        context.tr('{name} (current)', {
                          'name':
                              _original.reportingManager ??
                              context.tr('Current manager'),
                        }),
                      ),
                    ),
                  const DropdownMenuItem(
                    value: _clearManager,
                    child: LocalizedText('No reporting manager'),
                  ),
                  ...managers.map(
                    (employee) => DropdownMenuItem(
                      value: employee.id,
                      child: Text(
                        '${employee.displayName} · ${employee.employeeCode}'
                        '${employee.isActive ? '' : context.tr('{name} (inactive)', {'name': ''})}',
                      ),
                    ),
                  ),
                ],
                onChanged: _isBusy
                    ? null
                    : (value) {
                        if (value != null) {
                          setState(() {
                            _managerChoice = value;
                            _clearServerErrors();
                          });
                        }
                      },
              ),
              if (_original.profile?.privateProfile case final profile?
                  when privateEditable)
                EmployeePrivateFields(
                  initial: profile.editableFields,
                  enabled: !_isBusy,
                  onChanged: (value) => setState(() {
                    _privateProfile = value;
                    _clearServerErrors();
                  }),
                ),
              const SizedBox(height: 24),
              Wrap(
                spacing: 12,
                runSpacing: 8,
                children: [
                  FilledButton.icon(
                    onPressed: _isBusy || _recoveryError != null || !_isDirty
                        ? null
                        : _save,
                    icon: _isBusy
                        ? const SizedBox(
                            width: 18,
                            height: 18,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.save_outlined),
                    label: LocalizedText(_isSaving ? 'Saving…' : 'Save'),
                  ),
                  OutlinedButton(
                    onPressed: _isBusy ? null : _leave,
                    child: const LocalizedText('Cancel'),
                  ),
                ],
              ),
            ],
          ),
        ],
      ),
    );
  }

  List<OrganizationReference> _withCurrentReference(
    List<OrganizationReference> options,
    OrganizationReference current,
  ) {
    if (options.any((item) => item.id == current.id)) return options;
    return [...options, current];
  }

  void _clearErrorsWithRebuild() => setState(_clearServerErrors);
}

class _EmployeeFormNotice extends StatelessWidget {
  final String message;
  final bool isError;
  final VoidCallback? onRetry;
  final String retryLabel;

  const _EmployeeFormNotice({
    required this.message,
    required this.isError,
    this.onRetry,
    this.retryLabel = 'Retry',
  });

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.all(16),
      child: Semantics(
        liveRegion: true,
        child: Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: isError ? colors.errorContainer : colors.surfaceContainer,
            borderRadius: BorderRadius.circular(12),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                context.tr(message),
                style: TextStyle(
                  color: isError ? colors.onErrorContainer : colors.onSurface,
                ),
              ),
              if (onRetry != null)
                TextButton(
                  onPressed: onRetry,
                  child: LocalizedText(retryLabel),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
