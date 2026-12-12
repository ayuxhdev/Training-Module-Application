from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("assessments", "0004_exam_content_language")]
    operations = [migrations.AlterModelOptions(name="assessment", options={
        "permissions": [
            ("evaluate_descriptive", "Can evaluate descriptive examination responses"),
            ("evaluate_company_exams", "Can evaluate examinations across the company"),
        ],
    })]
