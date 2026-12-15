import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/data/repositories/management_repository.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class EmployeeLoginDialog extends ConsumerStatefulWidget {
  const EmployeeLoginDialog({super.key, required this.employee});
  final DirectoryEmployee employee;

  @override
  ConsumerState<EmployeeLoginDialog> createState() =>
      _EmployeeLoginDialogState();
}

class _EmployeeLoginDialogState extends ConsumerState<EmployeeLoginDialog> {
  late final _actor = managementAccount(ref.read(authControllerProvider));
  final _form = GlobalKey<FormState>();
  final _username = TextEditingController();
  final _firstName = TextEditingController();
  final _lastName = TextEditingController();
  final _email = TextEditingController();
  final _search = TextEditingController();
  bool _link = false;
  bool _confirming = false;
  int _page = 1;
  String _query = '';
  CancelToken? _loading, _saving;
  Future<Map<String, dynamic>>? _choices;
  Object? _error;

  bool get _authorized {
    final auth = ref.read(authControllerProvider);
    return auth is AuthAuthenticated &&
        managementAccount(auth) == _actor &&
        canManageEmployeeLogin(auth.identity);
  }

  @override
  void dispose() {
    _loading?.cancel();
    _saving?.cancel();
    _username.dispose();
    _firstName.dispose();
    _lastName.dispose();
    _email.dispose();
    _search.dispose();
    super.dispose();
  }

  Future<Map<String, dynamic>> _loadOptions({
    required int page,
    required CancelToken cancelToken,
  }) async {
    try {
      return await ref
          .read(managementRepositoryProvider)
          .employeeLoginRequest(
            widget.employee.id,
            'options',
            page: page,
            search: _query,
            cancelToken: cancelToken,
          );
    } catch (error) {
      if (mounted &&
          !cancelToken.isCancelled &&
          error is ApiError &&
          error.statusCode == 401) {
        await ref.read(authControllerProvider.notifier).logout();
        return const {};
      }
      rethrow;
    }
  }

  void _load({int page = 1}) {
    if (!_authorized) return;
    _loading?.cancel();
    final token = CancelToken();
    _loading = token;
    _page = page;
    _choices = _loadOptions(page: page, cancelToken: token);
  }

  Future<void> _submit({int? accountId, String? accountName}) async {
    if (!_authorized || _saving != null || _confirming) return;
    final linking = accountId != null;
    if (!linking && !_form.currentState!.validate()) return;
    final username = linking ? accountName! : _username.text.trim();
    _confirming = true;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        title: LocalizedText(
          linking
              ? 'Link this login account?'
              : 'Create an inactive login account?',
        ),
        content: Text(
          context.tr('Link {account} to {employee}. This link is permanent.', {
            'account': username,
            'employee': widget.employee.displayName,
          }),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialog).pop(false),
            child: const LocalizedText('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(dialog).pop(true),
            child: const LocalizedText('Confirm'),
          ),
        ],
      ),
    );
    _confirming = false;
    if (!mounted || confirmed != true || !_authorized) return;
    final token = CancelToken();
    setState(() {
      _saving = token;
      _error = null;
    });
    try {
      final response = await ref
          .read(managementRepositoryProvider)
          .employeeLoginRequest(
            widget.employee.id,
            linking ? 'link' : 'create',
            cancelToken: token,
            data: {
              'confirm': true,
              if (linking)
                'account_id': accountId
              else ...{
                'username': username,
                'first_name': _firstName.text.trim(),
                'last_name': _lastName.text.trim(),
                'email': _email.text.trim(),
              },
            },
          );
      if (!mounted || !_authorized) return;
      if (response['employee_id'] != widget.employee.id) {
        throw const FormatException('Employee identity mismatch.');
      }
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted || token.isCancelled) return;
      if (error is ApiError && error.statusCode == 401) {
        await ref.read(authControllerProvider.notifier).logout();
        return;
      }
      if (_authorized) setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _saving = null);
    }
  }

  String _errorText(Object error) {
    if (error is ApiError) {
      final details = error.details;
      if (error.statusCode == 400) {
        if (details is Map && details.isNotEmpty) {
          return details.values
              .expand((value) => value is List ? value : [value])
              .map((value) => context.tr(value.toString()))
              .join('\n');
        }
        final message = error.message.trim();
        if (message.isNotEmpty && message != 'An API error occurred.') {
          return context.tr(message);
        }
      }
      if (error.statusCode == 403) {
        return context.tr(
          'You are not authorized to manage this login account.',
        );
      }
      if (error.statusCode == 409) {
        final message = error.message.trim();
        if (message.startsWith('This account is already linked')) {
          return context.tr(message);
        }
        return context.tr(
          'The employee already has a login account. Refresh the profile.',
        );
      }
      if (error.statusCode == 404) {
        return context.tr('This login account is no longer available.');
      }
    }
    return context.tr('Could not load or save the login account. Try again.');
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(authControllerProvider, (_, next) {
      if (managementAccount(next) != _actor) {
        _loading?.cancel();
        _saving?.cancel();
      }
    });
    ref.watch(authControllerProvider);
    return AlertDialog(
      scrollable: true,
      title: const LocalizedText('Manage employee login'),
      content: !_authorized
          ? const LocalizedText(
              'You are not authorized to manage this login account.',
            )
          : SizedBox(
              width: 440,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(widget.employee.displayName),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const LocalizedText('Link an existing account'),
                    value: _link,
                    onChanged: _saving != null
                        ? null
                        : (value) => setState(() {
                            _link = value;
                            _error = null;
                            if (value) _load();
                          }),
                  ),
                  if (_error case final error?)
                    Text(
                      _errorText(error),
                      style: TextStyle(
                        color: Theme.of(context).colorScheme.error,
                      ),
                    ),
                  if (_saving != null) const LinearProgressIndicator(),
                  if (_link) ...[
                    TextField(
                      controller: _search,
                      enabled: _saving == null,
                      maxLength: 150,
                      decoration: InputDecoration(
                        labelText: context.tr('Search login accounts'),
                        suffixIcon: IconButton(
                          tooltip: context.tr('Search login accounts'),
                          onPressed: _saving != null ? null : _find,
                          icon: const Icon(Icons.search),
                        ),
                      ),
                      textInputAction: TextInputAction.search,
                      onSubmitted: (_) => _find(),
                    ),
                    FutureBuilder<Map<String, dynamic>>(
                      future: _choices,
                      builder: (context, snapshot) {
                        if (snapshot.connectionState != ConnectionState.done) {
                          return const Center(
                            child: CircularProgressIndicator(),
                          );
                        }
                        if (snapshot.hasError) {
                          return Column(
                            children: [
                              Text(_errorText(snapshot.error!)),
                              TextButton(
                                onPressed: () =>
                                    setState(() => _load(page: _page)),
                                child: const LocalizedText('Retry'),
                              ),
                            ],
                          );
                        }
                        final response = snapshot.data ?? {};
                        final rows = (response['results'] as List? ?? [])
                            .cast<Map<String, dynamic>>();
                        return Column(
                          children: [
                            if (rows.isEmpty)
                              const LocalizedText(
                                'No eligible login accounts found.',
                              ),
                            for (final row in rows)
                              ListTile(
                                contentPadding: EdgeInsets.zero,
                                title: Text(row['username'] as String),
                                subtitle: LocalizedText(
                                  row['is_active'] == true
                                      ? 'Active'
                                      : 'Inactive',
                                ),
                                onTap: _saving == null
                                    ? () => _submit(
                                        accountId: row['id'] as int,
                                        accountName: row['username'] as String,
                                      )
                                    : null,
                              ),
                            Wrap(
                              children: [
                                if (_page > 1)
                                  TextButton(
                                    onPressed: _saving == null
                                        ? () => setState(
                                            () => _load(page: _page - 1),
                                          )
                                        : null,
                                    child: const LocalizedText('Previous page'),
                                  ),
                                if (response['next'] != null)
                                  TextButton(
                                    onPressed: _saving == null
                                        ? () => setState(
                                            () => _load(page: _page + 1),
                                          )
                                        : null,
                                    child: const LocalizedText('Next page'),
                                  ),
                              ],
                            ),
                          ],
                        );
                      },
                    ),
                  ] else ...[
                    const LocalizedText(
                      'New accounts start inactive with password sign-in disabled.',
                    ),
                    Form(
                      key: _form,
                      child: Column(
                        children: [
                          TextFormField(
                            controller: _username,
                            maxLength: 150,
                            enabled: _saving == null,
                            autocorrect: false,
                            decoration: InputDecoration(
                              labelText: context.tr('Username'),
                            ),
                            validator: (value) =>
                                value?.trim().isNotEmpty == true
                                ? null
                                : context.tr('This field is required.'),
                          ),
                          for (final (controller, label) in [
                            (_firstName, 'First name'),
                            (_lastName, 'Last name'),
                          ])
                            TextFormField(
                              controller: controller,
                              maxLength: 150,
                              enabled: _saving == null,
                              decoration: InputDecoration(
                                labelText: context.tr(label),
                              ),
                            ),
                          TextFormField(
                            controller: _email,
                            maxLength: 254,
                            enabled: _saving == null,
                            keyboardType: TextInputType.emailAddress,
                            decoration: InputDecoration(
                              labelText: context.tr('Account email'),
                            ),
                          ),
                        ],
                      ),
                    ),
                    FilledButton(
                      onPressed: _saving == null ? () => _submit() : null,
                      child: const LocalizedText('Create login account'),
                    ),
                  ],
                ],
              ),
            ),
      actions: [
        TextButton(
          onPressed: _saving == null ? () => Navigator.of(context).pop() : null,
          child: const LocalizedText('Close'),
        ),
      ],
    );
  }

  void _find() => setState(() {
    _query = _search.text.trim();
    _load();
  });
}
