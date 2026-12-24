import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:training_app/core/localization/app_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:training_app/core/errors/api_error.dart';
import 'package:training_app/core/presentation/components/api_error_view.dart';
import 'package:training_app/core/presentation/components/content_skeleton.dart';
import 'package:training_app/core/presentation/components/custom_card.dart';
import 'package:training_app/core/theme/app_spacing.dart';
import 'package:training_app/features/auth/domain/models/auth_state.dart';
import 'package:training_app/features/auth/presentation/controllers/auth_controller.dart';
import 'package:training_app/features/management/domain/models/management_models.dart';
import 'package:training_app/features/management/presentation/controllers/management_controller.dart';

class AssessmentFormScreen extends ConsumerStatefulWidget {
  final int versionId;
  final int? assessmentId;
  final ManagedAssessment? initialAssessment;
  final ManagedVersionDetail? versionDetail;

  const AssessmentFormScreen({
    super.key,
    required this.versionId,
    this.assessmentId,
    this.initialAssessment,
    this.versionDetail,
  });

  @override
  ConsumerState<AssessmentFormScreen> createState() =>
      _AssessmentFormScreenState();
}

class _AssessmentFormScreenState extends ConsumerState<AssessmentFormScreen> {
  final _formKey = GlobalKey<FormState>();

  late String _kind;
  late TextEditingController _titleController;
  int? _selectedModuleId;
  late TextEditingController _sequenceController;
  late TextEditingController _passPercentageController;
  late TextEditingController _maxAttemptsController;
  late TextEditingController _timeLimitMinutesController;
  late bool _isRequired;
  late bool _shuffleQuestions;
  late bool _shuffleOptions;
  String _lastQuizPassPercentage = '80.00';
  bool _lastQuizIsRequired = false;

  bool _isSubmitting = false;
  CancelToken? _activeRequest;
  String? _serverError;
  Map<String, String> _fieldErrors = const {};

  bool _initialLoaded = false;
  String? _initialKind;
  String? _initialTitle;
  int? _initialModuleId;
  int? _initialSequence;
  String? _initialPassPercentage;
  int? _initialMaxAttempts;
  int? _initialTimeLimit;
  bool? _initialIsRequired;
  bool? _initialShuffleQuestions;
  bool? _initialShuffleOptions;

  late String _account;

  bool get _isEditing => widget.assessmentId != null;

  bool get _isDirty {
    if (!_initialLoaded) return false;
    final currentTitle = _titleController.text.trim();
    final currentSeq = int.tryParse(_sequenceController.text.trim());
    final currentPass = _passPercentageController.text.trim();
    final currentAttempts = int.tryParse(_maxAttemptsController.text.trim());
    final currentTime = int.tryParse(_timeLimitMinutesController.text.trim());

    if (!_isEditing) {
      return _kind != 'QUIZ' ||
          currentTitle.isNotEmpty ||
          _selectedModuleId != null ||
          (currentSeq != null && currentSeq != 1) ||
          currentPass != '80.00' ||
          (currentAttempts != null && currentAttempts != 3) ||
          currentTime != null ||
          _isRequired ||
          _shuffleQuestions ||
          _shuffleOptions;
    }

    return _kind != _initialKind ||
        currentTitle != (_initialTitle ?? '') ||
        _selectedModuleId != _initialModuleId ||
        currentSeq != _initialSequence ||
        currentPass != (_initialPassPercentage ?? '80.00') ||
        currentAttempts != _initialMaxAttempts ||
        currentTime != _initialTimeLimit ||
        _isRequired != _initialIsRequired ||
        _shuffleQuestions != (_initialShuffleQuestions ?? false) ||
        _shuffleOptions != (_initialShuffleOptions ?? false);
  }

  @override
  void initState() {
    super.initState();
    final auth = ref.read(authControllerProvider);
    _account = managementAccount(auth) ?? '';

    _kind = 'QUIZ';
    _titleController = TextEditingController();
    _sequenceController = TextEditingController(text: '1');
    _passPercentageController = TextEditingController(text: '80.00');
    _maxAttemptsController = TextEditingController(text: '3');
    _timeLimitMinutesController = TextEditingController();
    _isRequired = false;
    _shuffleQuestions = false;
    _shuffleOptions = false;

    final initial = widget.initialAssessment;
    if (initial != null) {
      _populateFromAssessment(initial);
    } else if (!_isEditing) {
      _initialLoaded = true;
    }
  }

  void _populateFromAssessment(ManagedAssessment assessment) {
    _kind = assessment.kind.toUpperCase();
    final effectivePass = _kind == 'FINAL'
        ? '100.00'
        : assessment.passPercentage;
    final effectiveShuffleQ = _kind == 'FINAL'
        ? true
        : assessment.shuffleQuestions;
    final effectiveShuffleO = _kind == 'FINAL'
        ? true
        : assessment.shuffleOptions;

    _initialKind = _kind;
    _initialTitle = assessment.title;
    _initialModuleId = assessment.moduleId;
    _initialSequence = assessment.sequence;
    _initialPassPercentage = effectivePass;
    _initialMaxAttempts = assessment.maxAttempts;
    _initialTimeLimit = assessment.timeLimitMinutes;
    _initialIsRequired = _kind == 'FINAL' ? true : assessment.isRequired;
    _initialShuffleQuestions = effectiveShuffleQ;
    _initialShuffleOptions = effectiveShuffleO;

    if (_kind == 'QUIZ') {
      _lastQuizPassPercentage = effectivePass;
      _lastQuizIsRequired = assessment.isRequired;
    }

    _titleController.text = assessment.title;
    _selectedModuleId = assessment.moduleId;
    _sequenceController.text = assessment.sequence.toString();
    _passPercentageController.text = effectivePass;
    _maxAttemptsController.text = assessment.maxAttempts.toString();
    _timeLimitMinutesController.text =
        assessment.timeLimitMinutes?.toString() ?? '';
    _isRequired = _kind == 'FINAL' ? true : assessment.isRequired;
    _shuffleQuestions = effectiveShuffleQ;
    _shuffleOptions = effectiveShuffleO;
    _initialLoaded = true;
  }

  @override
  void dispose() {
    _activeRequest?.cancel('AssessmentFormScreen disposed');
    _titleController.dispose();
    _sequenceController.dispose();
    _passPercentageController.dispose();
    _maxAttemptsController.dispose();
    _timeLimitMinutesController.dispose();
    super.dispose();
  }

  Map<String, String> _fieldErrorsFrom(ApiError error) {
    final details = error.details;
    if (details is! Map) return const {};
    final result = <String, String>{};
    for (final entry in details.entries) {
      final key = entry.key.toString();
      final value = entry.value;
      if (value is String && value.isNotEmpty) {
        result[key] = value;
      } else if (value is List && value.isNotEmpty) {
        result[key] = value.map((item) => item.toString()).join(' ');
      }
    }
    return result;
  }

  String? _nonFieldErrorFrom(ApiError error) {
    final details = error.details;
    if (details is! Map) return null;
    final value = details['non_field_errors'] ?? details['detail'];
    if (value is String && value.isNotEmpty) return value;
    if (value is List && value.isNotEmpty) {
      return value.map((item) => item.toString()).join(' ');
    }
    return null;
  }

  Future<bool> _onWillPop() async {
    if (!_isDirty || _isSubmitting) return true;
    final discard = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const LocalizedText('Discard changes?'),
        content: const LocalizedText(
          'You have unsaved changes. Are you sure you want to discard them?',
        ),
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
    return discard ?? false;
  }

  Future<void> _submit() async {
    if (_isSubmitting) return;

    final auth = ref.read(authControllerProvider);
    final currentAccount = managementAccount(auth) ?? '';
    if (currentAccount != _account) {
      setState(() {
        _serverError =
            'Account context changed. Please reload the form to submit.';
      });
      return;
    }

    if (!(_formKey.currentState?.validate() ?? false)) {
      return;
    }

    if (_kind == 'QUIZ' && _selectedModuleId == null) {
      setState(() {
        _fieldErrors = {
          ..._fieldErrors,
          'module_id': 'Module is required for a quiz.',
        };
      });
      return;
    }

    setState(() {
      _isSubmitting = true;
      _serverError = null;
      _fieldErrors = const {};
    });

    final cancelToken = CancelToken();
    _activeRequest = cancelToken;

    final isFinal = _kind == 'FINAL';
    final title = _titleController.text.trim();
    final sequence = isFinal ? 1 : int.parse(_sequenceController.text.trim());
    final passPercentage = isFinal
        ? 100.00
        : (double.tryParse(_passPercentageController.text.trim()) ?? 80.00);
    final maxAttempts = int.tryParse(_maxAttemptsController.text.trim()) ?? 3;
    final timeLimitStr = _timeLimitMinutesController.text.trim();
    final timeLimit = timeLimitStr.isEmpty ? null : int.tryParse(timeLimitStr);
    final isRequired = isFinal ? true : _isRequired;
    final shuffleQuestions = isFinal ? true : _shuffleQuestions;
    final shuffleOptions = isFinal ? true : _shuffleOptions;

    try {
      if (_isEditing) {
        await ref
            .read(assessmentMutationProvider)
            .update(
              versionId: widget.versionId,
              assessmentId: widget.assessmentId!,
              kind: _kind,
              title: title,
              moduleId: isFinal ? null : _selectedModuleId,
              clearModuleId: isFinal,
              sequence: sequence,
              passPercentage: passPercentage,
              maxAttempts: maxAttempts,
              timeLimitMinutes: timeLimit,
              clearTimeLimit: timeLimit == null,
              isRequired: isRequired,
              shuffleQuestions: shuffleQuestions,
              shuffleOptions: shuffleOptions,
              cancelToken: cancelToken,
            );
        ref.invalidate(
          managedAssessmentDetailProvider((
            versionId: widget.versionId,
            assessmentId: widget.assessmentId!,
          )),
        );
      } else {
        await ref
            .read(assessmentMutationProvider)
            .create(
              versionId: widget.versionId,
              kind: _kind,
              title: title,
              moduleId: isFinal ? null : _selectedModuleId,
              sequence: sequence,
              passPercentage: passPercentage,
              maxAttempts: maxAttempts,
              timeLimitMinutes: timeLimit,
              isRequired: isRequired,
              shuffleQuestions: shuffleQuestions,
              shuffleOptions: shuffleOptions,
              cancelToken: cancelToken,
            );
      }

      ref.invalidate(managedVersionAssessmentsProvider);
      ref.invalidate(managedVersionDetailProvider(widget.versionId));

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              _isEditing
                  ? 'Assessment updated successfully.'
                  : 'Assessment created successfully.',
            ),
          ),
        );
        context.pop();
      }
    } on ApiError catch (error) {
      if (cancelToken.isCancelled) return;
      if (mounted) {
        setState(() {
          _fieldErrors = _fieldErrorsFrom(error);
          _serverError = _nonFieldErrorFrom(error) ?? error.message;
        });
      }
    } catch (e) {
      if (cancelToken.isCancelled) return;
      if (mounted) {
        setState(() {
          _serverError = 'An unexpected error occurred. Please try again.';
        });
      }
    } finally {
      if (mounted) {
        setState(() {
          _isSubmitting = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    final identity = auth is AuthAuthenticated ? auth.identity : null;

    final permitted = _isEditing
        ? (identity != null && canAccessAssessmentEditForm(identity))
        : (identity != null && canCreateAssessments(identity));

    if (!permitted) {
      return Scaffold(
        appBar: AppBar(
          title: Text(_isEditing ? 'Edit assessment' : 'Create assessment'),
        ),
        body: Center(
          child: Text(
            _isEditing
                ? 'You do not have permission to edit assessments.'
                : 'You do not have permission to create assessments.',
          ),
        ),
      );
    }

    final versionAsync = ref.watch(
      managedVersionDetailProvider(widget.versionId),
    );

    if (_isEditing && !_initialLoaded) {
      final assessmentAsync = ref.watch(
        managedAssessmentDetailProvider((
          versionId: widget.versionId,
          assessmentId: widget.assessmentId!,
        )),
      );

      return assessmentAsync.when(
        loading: () => Scaffold(
          appBar: AppBar(title: const LocalizedText('Edit assessment')),
          body: const Center(
            child: CardListSkeleton(message: 'Loading assessment...'),
          ),
        ),
        error: (error, _) => Scaffold(
          appBar: AppBar(title: const LocalizedText('Edit assessment')),
          body: ApiErrorView(
            error: error,
            onRetry: () => ref.refresh(
              managedAssessmentDetailProvider((
                versionId: widget.versionId,
                assessmentId: widget.assessmentId!,
              )).future,
            ),
          ),
        ),
        data: (assessment) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted && !_initialLoaded) {
              setState(() {
                _populateFromAssessment(assessment);
              });
            }
          });
          return Scaffold(
            appBar: AppBar(title: const LocalizedText('Edit assessment')),
            body: const Center(
              child: CardListSkeleton(message: 'Initializing form...'),
            ),
          );
        },
      );
    }

    final modules =
        versionAsync.asData?.value.modules ??
        widget.versionDetail?.modules ??
        const [];

    return PopScope(
      canPop: !_isDirty || _isSubmitting,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        final shouldPop = await _onWillPop();
        if (shouldPop && context.mounted) {
          context.pop();
        }
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(_isEditing ? 'Edit assessment' : 'Create assessment'),
        ),
        body: SingleChildScrollView(
          padding: const EdgeInsets.all(AppSpacing.md),
          child: Form(
            key: _formKey,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_serverError != null) ...[
                  Container(
                    padding: const EdgeInsets.all(AppSpacing.md),
                    decoration: BoxDecoration(
                      color: Theme.of(context).colorScheme.errorContainer,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Row(
                      children: [
                        Icon(
                          Icons.error_outline,
                          color: Theme.of(context).colorScheme.onErrorContainer,
                        ),
                        const SizedBox(width: AppSpacing.sm),
                        Expanded(
                          child: Text(
                            _serverError!,
                            style: TextStyle(
                              color: Theme.of(context)
                                  .colorScheme
                                  .onErrorContainer,
                              fontWeight: FontWeight.w500,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: AppSpacing.md),
                ],
                CustomCard(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      LocalizedText(
                        'Assessment details',
                        style: Theme.of(context).textTheme.titleMedium
                            ?.copyWith(fontWeight: FontWeight.bold),
                      ),
                      const SizedBox(height: AppSpacing.md),

                      // Kind
                      DropdownButtonFormField<String>(
                        isExpanded: true,
                        initialValue: _kind,
                        decoration: InputDecoration(
                          labelText: context.tr('Assessment type *'),
                          errorText: _fieldErrors['kind'],
                        ),
                        items: [
                          DropdownMenuItem(
                            value: 'QUIZ',
                            child: Text(context.tr('Module quiz (QUIZ)')),
                          ),
                          DropdownMenuItem(
                            value: 'FINAL',
                            child: Text(context.tr('Final assessment (FINAL)')),
                          ),
                        ],
                        onChanged: (value) {
                          if (value == null || value == _kind) return;
                          setState(() {
                            if (value == 'FINAL') {
                              _lastQuizIsRequired = _isRequired;
                              final prevPass = _passPercentageController.text
                                  .trim();
                              if (prevPass.isNotEmpty) {
                                _lastQuizPassPercentage = prevPass;
                              }
                              _kind = 'FINAL';
                              _selectedModuleId = null;
                              _sequenceController.text = '1';
                              _passPercentageController.text = '100.00';
                              _isRequired = true;
                              _shuffleQuestions = true;
                              _shuffleOptions = true;
                              final curAttempts = int.tryParse(
                                _maxAttemptsController.text.trim(),
                              );
                              if (curAttempts == null ||
                                  curAttempts < 1 ||
                                  curAttempts > 3) {
                                _maxAttemptsController.text = '3';
                              }
                            } else {
                              _kind = 'QUIZ';
                              _isRequired = _lastQuizIsRequired;
                              _passPercentageController.text =
                                  _lastQuizPassPercentage;
                              if (_initialLoaded && _isEditing) {
                                _shuffleQuestions =
                                    _initialShuffleQuestions ?? false;
                                _shuffleOptions =
                                    _initialShuffleOptions ?? false;
                              } else {
                                _shuffleQuestions = false;
                                _shuffleOptions = false;
                              }
                            }
                          });
                        },
                      ),
                      const SizedBox(height: AppSpacing.md),

                      if (_kind == 'FINAL') ...[
                        Container(
                          key: const ValueKey('final-rules-banner'),
                          padding: const EdgeInsets.all(AppSpacing.sm),
                          decoration: BoxDecoration(
                            color: Theme.of(context)
                                .colorScheme
                                .primaryContainer
                                .withAlpha(90),
                            borderRadius: BorderRadius.circular(8),
                          ),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Icon(
                                Icons.rule_folder_outlined,
                                size: 20,
                                color: Theme.of(context).colorScheme.primary,
                              ),
                              const SizedBox(width: AppSpacing.sm),
                              Expanded(
                                child: Text(
                                  context.tr(
                                    'Final exam rules: 100% pass requirement on objective questions, maximum 3 attempts, and required question/option shuffling. Descriptive questions use per-question evaluation criteria; behavioral questions are non-scoring.',
                                  ),
                                  style: Theme.of(context).textTheme.bodySmall,
                                ),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: AppSpacing.md),
                      ],

                      // Title
                      TextFormField(
                        controller: _titleController,
                        maxLength: 200,
                        decoration: InputDecoration(
                          labelText: context.tr('Title *'),
                          hintText: context.tr('e.g. Module 1 Knowledge Check'),
                          errorText: _fieldErrors['title'],
                        ),
                        validator: (value) {
                          final v = value?.trim() ?? '';
                          if (v.isEmpty) {
                            return context.tr('Title is required.');
                          }
                          if (v.length > 200) {
                            return context.tr(
                              'Title cannot exceed 200 characters.',
                            );
                          }
                          return null;
                        },
                      ),
                      const SizedBox(height: AppSpacing.md),

                      // Module (only if QUIZ)
                      if (_kind == 'QUIZ') ...[
                        DropdownButtonFormField<int>(
                          initialValue: _selectedModuleId,
                          decoration: InputDecoration(
                            labelText: context.tr('Module *'),
                            errorText:
                                _fieldErrors['module_id'] ??
                                _fieldErrors['module'],
                          ),
                          items: modules
                              .map(
                                (m) => DropdownMenuItem(
                                  value: m.id,
                                  child: LocalizedText(
                                    'Module {order}: {title}',
                                    values: {
                                      'order': m.order.toString(),
                                      'title': m.title,
                                    },
                                  ),
                                ),
                              )
                              .toList(),
                          onChanged: (val) {
                            setState(() {
                              _selectedModuleId = val;
                            });
                          },
                          validator: (val) {
                            if (_kind == 'QUIZ' && val == null) {
                              return context.tr('Please select a module.');
                            }
                            return null;
                          },
                        ),
                        const SizedBox(height: AppSpacing.md),
                        TextFormField(
                          controller: _sequenceController,
                          keyboardType: TextInputType.number,
                          decoration: InputDecoration(
                            labelText: context.tr('Sequence *'),
                            hintText: context.tr('e.g. 1'),
                            errorText: _fieldErrors['sequence'],
                          ),
                          validator: (value) {
                            if (_kind == 'FINAL') return null;
                            final v = int.tryParse(value?.trim() ?? '');
                            if (v == null || v < 1) {
                              return context.tr(
                                'Sequence must be an integer >= 1.',
                              );
                            }
                            return null;
                          },
                        ),
                        const SizedBox(height: AppSpacing.md),
                      ],

                      // Pass Percentage
                      TextFormField(
                        controller: _passPercentageController,
                        enabled: _kind != 'FINAL',
                        keyboardType: const TextInputType.numberWithOptions(
                          decimal: true,
                        ),
                        decoration: InputDecoration(
                          labelText: _kind == 'FINAL'
                              ? context.tr('Objective pass percentage (100%)')
                              : context.tr('Pass percentage (0 - 100) *'),
                          hintText: _kind == 'FINAL' ? null : 'e.g. 80.00',
                          helperText: _kind == 'FINAL'
                              ? context.tr(
                                  'Server-enforced at 100.00% for all objective questions in a final exam.',
                                )
                              : null,
                          helperMaxLines: 2,
                          errorText: _fieldErrors['pass_percentage'],
                        ),
                        validator: (value) {
                          if (_kind == 'FINAL') return null;
                          final v = double.tryParse(value?.trim() ?? '');
                          if (v == null || v < 0 || v > 100) {
                            return context.tr(
                              'Enter a valid percentage between 0 and 100.',
                            );
                          }
                          return null;
                        },
                      ),
                      const SizedBox(height: AppSpacing.md),

                      // Max Attempts
                      TextFormField(
                        controller: _maxAttemptsController,
                        keyboardType: TextInputType.number,
                        decoration: InputDecoration(
                          labelText: _kind == 'FINAL'
                              ? context.tr('Max attempts (1 - 3) *')
                              : context.tr('Max attempts *'),
                          hintText: context.tr('e.g. 3'),
                          helperText: _kind == 'FINAL'
                              ? context.tr(
                                  'Final examinations allow between 1 and 3 attempts.',
                                )
                              : null,
                          errorText: _fieldErrors['max_attempts'],
                        ),
                        validator: (value) {
                          final v = int.tryParse(value?.trim() ?? '');
                          if (v == null || v < 1) {
                            return context.tr('Max attempts must be >= 1.');
                          }
                          if (_kind == 'FINAL' && v > 3) {
                            return context.tr(
                              'Final examinations allow at most 3 attempts.',
                            );
                          }
                          return null;
                        },
                      ),
                      const SizedBox(height: AppSpacing.md),

                      // Time Limit Minutes (Optional)
                      TextFormField(
                        controller: _timeLimitMinutesController,
                        keyboardType: TextInputType.number,
                        decoration: InputDecoration(
                          labelText: context.tr(
                            'Time limit in minutes (optional)',
                          ),
                          hintText: context.tr('Leave empty for no limit'),
                          helperText: _kind == 'FINAL'
                              ? context.tr(
                                  'Optional while drafting; required before publishing the course.',
                                )
                              : null,
                          helperMaxLines: 2,
                          errorText: _fieldErrors['time_limit_minutes'],
                        ),
                        validator: (value) {
                          final str = value?.trim() ?? '';
                          if (str.isEmpty) return null;
                          final v = int.tryParse(str);
                          if (v == null || v < 1) {
                            return context.tr(
                              'Time limit must be >= 1 minute.',
                            );
                          }
                          return null;
                        },
                      ),
                      const SizedBox(height: AppSpacing.md),

                      // Is Required
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(context.tr('Required to pass training')),
                        subtitle: Text(
                          _kind == 'FINAL'
                              ? context.tr(
                                  'Final assessments are always required.',
                                )
                              : context.tr(
                                  'Required module quizzes must be passed before the next module or final assessment.',
                                ),
                        ),
                        value: _kind == 'FINAL' ? true : _isRequired,
                        onChanged: _kind == 'FINAL'
                            ? null
                            : (val) {
                                setState(() {
                                  _isRequired = val;
                                });
                              },
                      ),
                      SwitchListTile(
                        key: const ValueKey('shuffle-questions-switch'),
                        contentPadding: EdgeInsets.zero,
                        title: Text(context.tr('Shuffle question order')),
                        subtitle: Text(
                          _kind == 'FINAL'
                              ? context.tr('Required for final examinations.')
                              : context.tr(
                                  'Randomize question order for each attempt.',
                                ),
                        ),
                        value: _kind == 'FINAL' ? true : _shuffleQuestions,
                        onChanged: _kind == 'FINAL'
                            ? null
                            : (val) {
                                setState(() {
                                  _shuffleQuestions = val;
                                });
                              },
                      ),
                      SwitchListTile(
                        key: const ValueKey('shuffle-options-switch'),
                        contentPadding: EdgeInsets.zero,
                        title: Text(context.tr('Shuffle answer options')),
                        subtitle: Text(
                          _kind == 'FINAL'
                              ? context.tr('Required for final examinations.')
                              : context.tr(
                                  'Randomize option order on objective questions.',
                                ),
                        ),
                        value: _kind == 'FINAL' ? true : _shuffleOptions,
                        onChanged: _kind == 'FINAL'
                            ? null
                            : (val) {
                                setState(() {
                                  _shuffleOptions = val;
                                });
                              },
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: AppSpacing.lg),
                FilledButton.icon(
                  onPressed: _isSubmitting ? null : _submit,
                  icon: _isSubmitting
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Colors.white,
                          ),
                        )
                      : const Icon(Icons.save),
                  label: Text(
                    _isEditing ? 'Save changes' : 'Create assessment',
                  ),
                ),
                const SizedBox(height: AppSpacing.sm),
                OutlinedButton(
                  onPressed: _isSubmitting
                      ? null
                      : () async {
                          final shouldPop = await _onWillPop();
                          if (shouldPop && context.mounted) {
                            context.pop();
                          }
                        },
                  child: const LocalizedText('Cancel'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
